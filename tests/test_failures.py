from __future__ import annotations

from dataclasses import replace

import pytest

from orbee.core.errors import InvalidFailureError
from orbee.core.failures import FailureKind, TaskRef, group_failures
from tests.conftest import NOW, make_failure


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
