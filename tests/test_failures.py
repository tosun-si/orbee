from __future__ import annotations

from dataclasses import replace

import pytest

from orbee.core.errors import InvalidFailureError
from orbee.core.failures import VPC_SC, Failure, FailureFilter, FailureKind, TaskRef, cloud_run_kind, group_failures
from tests.conftest import NOW, make_failure, make_run_failure


class TestFailureKind:
    @pytest.mark.parametrize(
        ("task", "source_log", "message", "expected"),
        [
            # --- Case 1: entry labelled with a DAG and a task ---
            (TaskRef("sales_daily", "load_orders"), "airflow-worker", "Task failed with exception", FailureKind.TASK),
            # --- Case 2: DAG processor log ---
            (None, "airflow-dag-processor-manager", "SyntaxError: invalid syntax", FailureKind.DAG_IMPORT),
            # --- Case 3: broken DAG reported by the scheduler ---
            (None, "airflow-scheduler", "Broken DAG: [/home/airflow/gcs/dags/sales.py]", FailureKind.DAG_IMPORT),
            # --- Case 4: scheduler error naming no task ---
            (
                None,
                "airflow-scheduler",
                "Exception when executing SchedulerJob._run_scheduler_loop",
                FailureKind.COMPONENT,
            ),
        ],
    )
    def test_given_entry_when_reading_kind_then_classifies_it(
        self, task: TaskRef | None, source_log: str, message: str, expected: FailureKind
    ) -> None:
        # given
        failure = make_failure(5, task=task, source_log=source_log, message=message)

        # when / then
        assert failure.kind is expected

    def test_given_multiline_message_when_reading_headline_then_returns_first_non_blank_line(self) -> None:
        # given
        failure = make_failure(5, message="\n  Task failed with exception\nTraceback (most recent call last):")

        # when / then
        assert failure.headline == "Task failed with exception"

    def test_given_naive_timestamp_when_creating_then_raises(self) -> None:
        with pytest.raises(InvalidFailureError):
            replace(make_failure(5), timestamp=NOW.replace(tzinfo=None))

    @pytest.mark.parametrize("field_name", ["project_id", "service", "workload", "source_log", "log_entry_id"])
    def test_given_empty_required_field_when_creating_then_raises(self, field_name: str) -> None:
        with pytest.raises(InvalidFailureError):
            replace(make_failure(5), **{field_name: ""})


class TestGroupFailures:
    def test_given_entries_of_one_task_run_when_grouping_then_collapses_them_across_attempts(self) -> None:
        # given
        first_try = make_failure(30, task=TaskRef("sales_daily", "load_orders", "run-1", try_number=1))
        second_try = make_failure(10, task=TaskRef("sales_daily", "load_orders", "run-1", try_number=2))

        # when
        [group] = group_failures([first_try, second_try])

        # then
        assert (group.count, group.first_seen, group.latest) == (2, first_try.timestamp, second_try)

    def test_given_two_runs_of_a_task_when_grouping_then_keeps_one_group_per_run(self) -> None:
        # given
        failures = [
            make_failure(30, task=TaskRef("sales_daily", "load_orders", "run-1")),
            make_failure(10, task=TaskRef("sales_daily", "load_orders", "run-2")),
        ]

        # when
        groups = group_failures(failures)

        # then
        assert [group.latest.task.run for group in groups] == ["run-2", "run-1"]

    def test_given_recurring_component_error_when_grouping_then_groups_by_headline(self) -> None:
        # given
        failures = [
            make_failure(minutes, task=None, source_log="airflow-scheduler", message=f"DB timeout\nattempt {minutes}")
            for minutes in (5, 15, 25)
        ]

        # when
        [group] = group_failures(failures)

        # then
        assert group.count == 3

    def test_given_same_task_in_two_projects_when_grouping_then_keeps_them_apart(self) -> None:
        # given
        failures = [make_failure(5, "solis-dev"), make_failure(5, "solis-prd")]

        # when / then
        assert len(group_failures(failures)) == 2


class TestCloudRunKind:
    @pytest.mark.parametrize(
        ("source_log", "execution", "expected"),
        [
            # --- Case 1: request log, a 5xx answer ---
            ("run.googleapis.com/requests", None, FailureKind.REQUEST),
            # --- Case 2: platform log, container crash or memory limit ---
            ("run.googleapis.com/varlog/system", None, FailureKind.CONTAINER),
            # --- Case 3: application log on stderr ---
            ("run.googleapis.com/stderr", None, FailureKind.APPLICATION),
            # --- Case 4: any entry of a job execution ---
            ("run.googleapis.com/stderr", "nightly-export-x7k2p", FailureKind.JOB_EXECUTION),
        ],
    )
    def test_given_cloud_run_entry_when_classifying_then_returns_its_kind(
        self, source_log: str, execution: str | None, expected: FailureKind
    ) -> None:
        assert cloud_run_kind(source_log, execution) is expected


class TestGroupCloudRunFailures:
    def test_given_5xx_of_one_service_when_grouping_then_groups_by_status(self) -> None:
        # given
        failures = [
            make_run_failure(5, message="HTTP 503 GET /orders/1"),
            make_run_failure(6, message="HTTP 503 GET /orders/2"),
            make_run_failure(7, http_status=500, message="HTTP 500 POST /orders"),
        ]

        # when
        groups = group_failures(failures)

        # then
        assert sorted((group.latest.subject, group.count) for group in groups) == [("HTTP 500", 1), ("HTTP 503", 2)]

    def test_given_errors_of_one_job_execution_when_grouping_then_collapses_them(self) -> None:
        # given
        failures = [
            make_run_failure(
                minutes,
                source_log="run.googleapis.com/stderr",
                http_status=None,
                execution="export-x7k2p",
                workload="export",
                message=f"KeyError: 'id' at row {minutes}",
            )
            for minutes in (5, 6, 7)
        ]

        # when
        [group] = group_failures(failures)

        # then
        assert (group.latest.kind, group.latest.subject, group.count) == (FailureKind.JOB_EXECUTION, "export-x7k2p", 3)

    def test_given_same_status_in_two_services_when_grouping_then_keeps_them_apart(self) -> None:
        # given
        failures = [make_run_failure(5, workload="api"), make_run_failure(5, workload="front")]

        # when / then
        assert len(group_failures(failures)) == 2


def _denial(minutes_ago: int, perimeter: str = "data_perimeter", resource: str = "projects/1") -> Failure:
    return replace(
        make_run_failure(minutes_ago),
        service=VPC_SC,
        workload="etl@solis-dev.iam.gserviceaccount.com",
        source_log="cloudaudit.googleapis.com/policy",
        kind=FailureKind.DENIED,
        message=f"NO_MATCHING_ACCESS_LEVEL: bigquery.googleapis.com InsertJob\non {resource}",
        http_status=None,
        perimeter=perimeter,
    )


class TestGroupVpcScDenials:
    def test_given_denials_of_one_call_on_several_resources_when_grouping_then_collapses_them(self) -> None:
        # given: the same refused call, on two resources
        failures = [_denial(5, resource="projects/1"), _denial(3, resource="projects/2")]

        # when
        groups = group_failures(failures)

        # then
        assert [(group.latest.subject, group.count) for group in groups] == [("perimeter data_perimeter", 2)]

    def test_given_the_same_call_refused_by_two_perimeters_when_grouping_then_keeps_them_apart(self) -> None:
        # given
        failures = [_denial(5, perimeter="data_perimeter"), _denial(3, perimeter="ml_perimeter")]

        # when / then
        assert len(group_failures(failures)) == 2

    def test_given_the_vpc_sc_service_when_filtering_then_keeps_only_the_denials(self) -> None:
        # given
        match = FailureFilter(service=VPC_SC)

        # when / then
        assert match.matches(_denial(5)) and not match.matches(make_run_failure(5))
