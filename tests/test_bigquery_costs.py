from __future__ import annotations

import json
from datetime import timedelta
from functools import partial
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from google.api_core.exceptions import Forbidden
from mcp.client import Client
from typer.testing import CliRunner

from orbee import cli, service
from orbee.adapters.bigquery_jobs import MAX_GROUPS, BigQueryJobsSource, CloudAssetDatasetLocations, build_jobs_query
from orbee.core.bigquery_costs import (
    TIB,
    CostlyJob,
    Usage,
    estimate_usd,
    format_bytes,
    merge,
    region_of,
)
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from orbee.mcp import build_server
from tests.conftest import NOW, FakeBigQueryJobsSource, FakeDatasetLocations, make_region_usage
from tests.test_cli import _fake_services

PARENT = "organizations/123456789012"
SINCE = NOW - timedelta(days=30)


def _clock():
    return NOW


def _job(job_id: str, billed: int, project: str = "solis-dev", region: str = "region-eu") -> CostlyJob:
    return CostlyJob(project, job_id, region, "alice@example.com", NOW - timedelta(hours=1), "SELECT", billed, 0)


class TestCore:
    @pytest.mark.parametrize(
        ("location", "region"),
        [("EU", "region-eu"), ("europe-west1", "region-europe-west1"), ("region-us", "region-us")],
    )
    def test_given_a_dataset_location_when_converting_then_gives_its_qualifier(self, location, region) -> None:
        assert region_of(location) == region

    def test_given_a_blank_region_when_converting_then_rejects_it(self) -> None:
        with pytest.raises(InvalidScopeError):
            region_of(" ")

    def test_given_one_tib_when_estimating_then_uses_the_on_demand_list_price(self) -> None:
        assert estimate_usd(2 * TIB) == 12.5

    @pytest.mark.parametrize(("value", "text"), [(512, "512 B"), (1536, "1.5 KiB"), (3 * TIB, "3.0 TiB")])
    def test_given_bytes_when_formatting_then_uses_binary_units(self, value, text) -> None:
        assert format_bytes(value) == text

    def test_given_two_regions_when_merging_then_sums_a_project_seen_in_both_and_ranks_by_bytes(self) -> None:
        # given
        eu = make_region_usage("region-eu", {"solis-dev": 100, "billing": 300}, (_job("a", 100),))
        us = make_region_usage("region-us", {"solis-dev": 250}, (_job("b", 250, region="region-us"),))

        # when
        total, projects, _, jobs = merge([eu, us], top=1)

        # then
        assert total == Usage("total", 3, 650, 0)
        assert projects == (Usage("solis-dev", 2, 350, 0),)
        assert [job.job_id for job in jobs] == ["b"]

    def test_given_a_job_when_linking_then_points_to_the_console_job_page(self) -> None:
        assert _job("job_1", 1, region="region-europe-west1").console_url == (
            "https://console.cloud.google.com/bigquery?project=solis-dev&j=bq:europe-west1:job_1&page=queryresults"
        )


class TestService:
    def test_given_no_region_when_reading_then_reads_the_dataset_locations_and_both_multi_regions(self) -> None:
        # given
        jobs = FakeBigQueryJobsSource({"region-europe-west1": make_region_usage("region-europe-west1", {"p": 10})})

        # when
        report = service.bigquery_costs(
            PARENT, SINCE, jobs=jobs, locations=FakeDatasetLocations(["europe-west1", "EU"]), clock=_clock
        )

        # then
        assert report.regions == ("region-eu", "region-europe-west1", "region-us")
        assert [read[0] for read in sorted(jobs.reads)] == ["region-eu", "region-europe-west1", "region-us"]
        assert (report.total.bytes_billed, report.complete) == (10, True)

    def test_given_named_regions_when_reading_then_reads_only_them_without_listing_datasets(self) -> None:
        jobs = FakeBigQueryJobsSource()

        report = service.bigquery_costs(
            PARENT,
            SINCE,
            regions=["europe-west1", "europe-west1"],
            jobs=jobs,
            locations=FakeDatasetLocations(error="must not be called"),
            clock=_clock,
        )

        assert (report.regions, report.regions_from) == (("region-europe-west1",), "named by the caller")

    def test_given_a_folder_parent_when_reading_then_keeps_the_jobs_of_its_projects(self) -> None:
        jobs = FakeBigQueryJobsSource()

        service.bigquery_costs(
            "folders/42", SINCE, top=3, regions=["eu"], jobs=jobs, locations=FakeDatasetLocations(), clock=_clock
        )

        assert jobs.reads == [("region-eu", 42, 3)]

    def test_given_one_unreadable_region_when_reading_then_answers_partially_and_names_it(self) -> None:
        jobs = FakeBigQueryJobsSource({"region-us": "you need bigquery.jobs.listAll"})

        report = service.bigquery_costs(PARENT, SINCE, jobs=jobs, locations=FakeDatasetLocations(), clock=_clock)

        assert report.regions == ("region-eu",)
        assert report.region_errors == ("region-us: you need bigquery.jobs.listAll",)
        assert report.complete is False

    def test_given_no_readable_region_when_reading_then_raises_instead_of_answering_zero(self) -> None:
        jobs = FakeBigQueryJobsSource({"region-eu": "denied", "region-us": "denied"})

        with pytest.raises(SourceUnavailableError, match="denied"):
            service.bigquery_costs(PARENT, SINCE, jobs=jobs, locations=FakeDatasetLocations(), clock=_clock)

    def test_given_unlistable_datasets_when_reading_then_reads_the_multi_regions_and_says_so(self) -> None:
        report = service.bigquery_costs(
            PARENT,
            SINCE,
            jobs=FakeBigQueryJobsSource(),
            locations=FakeDatasetLocations(error="cannot list the datasets"),
            clock=_clock,
        )

        assert report.regions == ("region-eu", "region-us")
        assert (report.regions_error, report.complete) == ("cannot list the datasets", False)


class _FakeQueryJob:
    def __init__(self, rows: list[dict[str, Any]] | Exception) -> None:
        self._rows = rows

    def result(self) -> list[dict[str, Any]]:
        if isinstance(self._rows, Exception):
            raise self._rows
        return self._rows


class _FakeBigQueryClient:
    project = "platform"

    def __init__(self, rows: list[dict[str, Any]] | Exception) -> None:
        self._rows = rows
        self.calls: list[tuple[str, Any, str]] = []

    def query(self, sql: str, job_config: Any, location: str) -> _FakeQueryJob:
        self.calls.append((sql, job_config, location))
        return _FakeQueryJob(self._rows)


def _row(project_count: int = 1) -> dict[str, Any]:
    return {
        "total": {"name": "total", "jobs": 2, "bytes_billed": 300, "slot_ms": 7_200_000},
        "projects": [{"name": "solis-dev", "jobs": 2, "bytes_billed": 300, "slot_ms": 7_200_000}],
        "project_count": project_count,
        "principals": [{"name": "alice@example.com", "jobs": 2, "bytes_billed": 300, "slot_ms": 7_200_000}],
        "principal_count": 1,
        "top_jobs": [
            {
                "project_id": "solis-dev",
                "job_id": "job_1",
                "user_email": "alice@example.com",
                "creation_time": NOW,
                "statement_type": "SELECT",
                "reservation_id": None,
                "bytes_billed": 200,
                "slot_ms": 3_600_000,
            }
        ],
    }


class TestAdapter:
    def test_given_a_region_when_building_the_query_then_reads_its_view_without_the_query_text(self) -> None:
        sql, parameters = build_jobs_query("region-eu", SINCE, NOW, None, 5)

        assert "`region-eu`.INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION" in sql
        assert "query," not in sql.lower() and " query " not in sql.lower()
        assert {parameter.name: parameter.value for parameter in parameters}["top"] == 5

    @pytest.mark.parametrize(("region", "location"), [("region-eu", "EU"), ("region-europe-west1", "europe-west1")])
    def test_given_a_region_when_reading_then_runs_the_job_there(self, region, location) -> None:
        client = _FakeBigQueryClient([_row()])

        BigQueryJobsSource(client, 10**9).usage(region, SINCE, NOW, None, 5)

        assert client.calls[0][2] == location

    def test_given_a_row_when_reading_then_maps_usage_and_jobs(self) -> None:
        usage = BigQueryJobsSource(_FakeBigQueryClient([_row()]), 10**9).usage("region-eu", SINCE, NOW, None, 5)

        assert usage.total == Usage("total", 2, 300, 7_200_000)
        assert usage.projects[0].slot_hours == 2
        assert (usage.jobs[0].job_id, usage.jobs[0].region, usage.groups_cut) == ("job_1", "region-eu", False)

    def test_given_more_projects_than_returned_when_reading_then_says_they_are_cut(self) -> None:
        source = BigQueryJobsSource(_FakeBigQueryClient([_row(project_count=MAX_GROUPS + 1)]), 10**9)

        assert source.usage("region-eu", SINCE, NOW, None, 5).groups_cut is True

    def test_given_a_missing_permission_when_reading_then_names_it(self) -> None:
        source = BigQueryJobsSource(_FakeBigQueryClient(Forbidden("denied")), 10**9)

        with pytest.raises(SourceUnavailableError, match=r"bigquery\.jobs\.listAll"):
            source.usage("region-eu", SINCE, NOW, None, 5)

    def test_given_datasets_when_listing_locations_then_returns_each_once(self) -> None:
        results = [SimpleNamespace(location=location) for location in ("EU", "europe-west1", "EU", "")]

        locations = CloudAssetDatasetLocations(lambda request: results).locations(PARENT)

        assert locations == ["EU", "europe-west1"]


class TestCommandAndTool:
    def test_given_costs_when_running_with_json_then_prints_the_contract(self, monkeypatch) -> None:
        # given
        jobs = FakeBigQueryJobsSource(
            {"region-eu": make_region_usage("region-eu", {"solis-dev": TIB}, (_job("a", TIB),))}
        )
        monkeypatch.setattr(cli, "services", partial(_fake_services, bigquery_jobs=jobs))

        # when
        result = CliRunner().invoke(cli.app, ["bigquery-costs", "--since", "7d", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["projects"][0] == {
            "name": "solis-dev",
            "jobs": 1,
            "bytes_billed": TIB,
            "estimated_usd": 6.25,
            "slot_hours": 0.0,
        }
        assert payload["jobs"][0]["console_url"].startswith("https://console.cloud.google.com/bigquery")
        assert {"source", "scope", "window", "collected_at", "price_note", "not_checked"} <= payload.keys()

    def test_given_an_unreadable_region_when_running_then_exits_partial(self, monkeypatch) -> None:
        jobs = FakeBigQueryJobsSource({"region-us": "denied"})
        monkeypatch.setattr(cli, "services", partial(_fake_services, bigquery_jobs=jobs))

        result = CliRunner().invoke(cli.app, ["bigquery-costs"], env={"COLUMNS": "200"})

        assert result.exit_code == cli.PARTIAL_EXIT_CODE, result.output
        assert "region-us: denied" in result.output

    def test_given_named_regions_when_calling_the_tool_then_reads_them(self) -> None:
        # given
        jobs = FakeBigQueryJobsSource()
        server = build_server(lambda **kwargs: _fake_services(bigquery_jobs=jobs, **kwargs), lambda: NOW)

        async def call():
            async with Client(server) as client:
                return await client.call_tool("bigquery_costs", {"since": "7d", "regions": ["us"]})

        # when
        result = anyio.run(call)

        # then
        assert result.is_error is False
        assert result.structured_content["regions"] == ["region-us"]
        assert jobs.reads == [("region-us", None, 10)]
