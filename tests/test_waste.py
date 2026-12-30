from __future__ import annotations

import json
import re
from datetime import timedelta
from functools import partial
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from google.api_core.exceptions import Forbidden
from mcp.client import Client
from typer.testing import CliRunner

from orbee import cli, payloads, service
from orbee.adapters.recommender import PROJECT_ASSET_TYPE, CloudAssetResourceInventory, RecommenderApiSource
from orbee.core.errors import SourceUnavailableError
from orbee.core.permissions import READER_PERMISSIONS
from orbee.core.waste import (
    ADDRESS_IDLE,
    PERMISSIONS,
    RUN_COST,
    SQL_IDLE,
    SQL_OVERSIZED,
    UNATTENDED,
    VM_IDLE,
    VM_MACHINE_TYPE,
    Inventory,
    Money,
    Recommendation,
    Recommender,
    RecommenderCall,
    Resource,
    monthly,
    ranked,
    sum_savings,
    targets,
)
from orbee.mcp import build_server
from tests.conftest import NOW, FakeRecommendationSource, FakeResourceInventory
from tests.test_cli import _fake_services

PARENT = "organizations/123456789012"
VM = "compute.googleapis.com/Instance"
SQL = "sqladmin.googleapis.com/Instance"
RUN = "run.googleapis.com/Service"


def _clock():
    return NOW


def _reco(
    recommender: Recommender = VM_IDLE,
    project: str = "111",
    saving: float | None = None,
    priority: str = "P4",
    name: str = "r1",
    currency: str = "EUR",
) -> Recommendation:
    return Recommendation(
        recommender=recommender,
        name=name,
        project=project,
        location="europe-west1-b",
        target=f"//compute.googleapis.com/projects/{project}/zones/europe-west1-b/instances/vm-1",
        description="Save cost by stopping the idle VM 'vm-1'.",
        subtype="STOP_VM",
        priority=priority,
        state="ACTIVE",
        last_refresh=NOW - timedelta(days=1),
        monthly_cost=None if saving is None else Money(currency, -saving),
    )


def _inventory(*resources: Resource, projects: dict[str, str] | None = None) -> Inventory:
    return Inventory(resources, projects or {"111": "acme-dev", "222": "acme-prd"}, PARENT)


class TestCore:
    def test_given_a_cost_over_a_quarter_when_ramping_then_gives_a_month(self) -> None:
        assert monthly("EUR", -90.0, timedelta(days=90)) == Money("EUR", -30.0)

    def test_given_no_duration_when_ramping_then_gives_nothing(self) -> None:
        assert monthly("EUR", -90.0, timedelta(0)) is None

    def test_given_a_cost_rise_when_reading_the_saving_then_has_none(self) -> None:
        # A bigger machine type costs more: never a saving.
        rise = Recommendation(
            VM_MACHINE_TYPE, "r", "111", "z", "t", "d", None, "P2", "ACTIVE", None, Money("EUR", 12.0)
        )

        assert rise.monthly_saving is None

    def test_given_two_currencies_when_summing_then_keeps_each_unconverted(self) -> None:
        items = [_reco(saving=10), _reco(saving=5), _reco(saving=7, currency="USD"), _reco()]

        assert sum_savings(items) == (Money("EUR", 15.0), Money("USD", 7.0))

    def test_given_resources_when_planning_then_calls_each_recommender_once_per_project_and_location(self) -> None:
        # given
        resources = [
            Resource(VM, "111", "europe-west1-b"),
            Resource(VM, "111", "europe-west1-b"),
            Resource(SQL, "111", "europe-west1"),
            Resource("storage.googleapis.com/Bucket", "111", "EU"),
        ]

        # when
        planned = targets(resources)

        # then
        assert [(call.location, call.recommender) for call in planned] == [
            ("europe-west1", SQL_IDLE),
            ("europe-west1", SQL_OVERSIZED),
            ("europe-west1-b", VM_IDLE),
            ("europe-west1-b", VM_MACHINE_TYPE),
        ]
        assert (
            planned[0].parent
            == "projects/111/locations/europe-west1/recommenders/google.cloudsql.instance.IdleRecommender"
        )

    def test_given_recommendations_when_ranking_then_puts_the_largest_saving_then_the_highest_priority_first(
        self,
    ) -> None:
        items = [_reco(name="none-p4"), _reco(name="none-p2", priority="P2"), _reco(name="big", saving=40)]

        assert [item.name for item in ranked(items)] == ["big", "none-p2", "none-p4"]

    def test_given_the_catalog_when_reading_the_role_then_holds_every_recommender_permission(self) -> None:
        assert set(PERMISSIONS) <= set(READER_PERMISSIONS)

    @pytest.mark.parametrize(
        ("target", "expected"),
        [
            ("//compute.googleapis.com/projects/111/zones/z/instances/vm-1", "instances/vm-1"),
            ("//cloudresourcemanager.googleapis.com/projects/111", "project"),
        ],
    )
    def test_given_a_target_when_shortening_then_keeps_its_kind_and_name(self, target, expected) -> None:
        assert payloads.short_target(target, "acme-dev") == expected


class TestService:
    def test_given_resources_and_unattended_projects_when_reading_then_keeps_those_under_the_parent(self) -> None:
        # given
        call = "projects/111/locations/europe-west1/recommenders/google.run.service.CostRecommender"
        source = FakeRecommendationSource(
            {call: [_reco(RUN_COST, saving=3.5)]},
            unattended=[_reco(UNATTENDED, project="222", name="u1"), _reco(UNATTENDED, project="999", name="u2")],
        )

        # when
        report = service.waste(
            PARENT,
            inventory=FakeResourceInventory(_inventory(Resource(RUN, "111", "europe-west1"))),
            source=source,
            clock=_clock,
        )

        # then
        assert [item.name for item in report.recommendations] == ["r1", "u1"]
        assert report.complete and report.calls == 2 and report.evaluated == 2
        assert report.total == (Money("EUR", 3.5),)
        assert report.project_id("222") == "acme-prd"

    def test_given_more_calls_than_the_budget_when_reading_then_reports_those_left_out(self) -> None:
        # given
        resources = [Resource(VM, "111", "europe-west1-b"), Resource(SQL, "222", "europe-west1")]
        source = FakeRecommendationSource()

        # when
        report = service.waste(
            PARENT, 3, inventory=FakeResourceInventory(_inventory(*resources)), source=source, clock=_clock
        )

        # then
        assert len(source.calls) == 3  # unattended, then two of the four planned calls
        assert report.over_budget == 2
        assert not report.complete

    def test_given_one_call_denied_when_reading_then_reports_it_and_keeps_the_others(self) -> None:
        # given
        denied = "projects/111/locations/europe-west1/recommenders/google.run.service.CostRecommender"
        source = FakeRecommendationSource({denied: "you need recommender.runServiceCostRecommendations.list"})
        resources = [Resource(RUN, "111", "europe-west1"), Resource(VM, "222", "europe-west1-b")]

        # when
        report = service.waste(
            PARENT,
            unattended=False,
            inventory=FakeResourceInventory(_inventory(*resources)),
            source=source,
            clock=_clock,
        )

        # then
        assert [item.target for item in report.not_read] == [denied]
        assert report.evaluated == 2
        assert not report.complete

    def test_given_every_call_failing_when_reading_then_raises_rather_than_answering_empty(self) -> None:
        source = FakeRecommendationSource(unattended="quota exhausted")

        with pytest.raises(SourceUnavailableError, match="quota exhausted"):
            service.waste(PARENT, inventory=FakeResourceInventory(_inventory()), source=source, clock=_clock)

    def test_given_no_unattended_when_reading_then_skips_the_organization_call(self) -> None:
        source = FakeRecommendationSource()

        report = service.waste(
            PARENT, unattended=False, inventory=FakeResourceInventory(_inventory()), source=source, clock=_clock
        )

        assert source.calls == []
        assert report.complete and report.calls == 0

    def test_given_an_unreadable_inventory_when_reading_then_raises(self) -> None:
        with pytest.raises(SourceUnavailableError, match="denied"):
            service.waste(
                PARENT,
                inventory=FakeResourceInventory(error="denied"),
                source=FakeRecommendationSource(),
                clock=_clock,
            )


class _Response:
    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status_code = status
        self._body = body
        self.content = json.dumps(body).encode()
        self.text = json.dumps(body)

    def json(self) -> dict[str, Any]:
        return self._body


def _api(*responses: _Response) -> tuple[RecommenderApiSource, list[dict[str, Any]]]:
    sent: list[dict[str, Any]] = []
    queue = list(responses)

    def get(url: str, params: dict[str, Any], timeout: int) -> _Response:
        sent.append({"url": url, **params})
        return queue.pop(0)

    return RecommenderApiSource(get, "platform"), sent


def _item(state: str = "ACTIVE", **extra: Any) -> dict[str, Any]:
    return {
        "name": "projects/111/locations/europe-west1-b/recommenders/x/recommendations/abc",
        "description": "Save cost by stopping the idle VM.",
        "recommenderSubtype": "STOP_VM",
        "priority": "P4",
        "stateInfo": {"state": state},
        "lastRefreshTime": "2026-12-26T07:59:00Z",
        "targetResources": ["//compute.googleapis.com/projects/111/zones/europe-west1-b/instances/vm-1"],
        "primaryImpact": {
            "category": "COST",
            "costProjection": {
                "cost": {"currencyCode": "EUR", "units": "-24", "nanos": -500000000},
                "duration": "2592000s",
            },
        },
        **extra,
    }


CALL = RecommenderCall("111", "europe-west1-b", VM_IDLE)


class TestRecommenderApiSource:
    def test_given_two_pages_when_listing_then_reads_both_and_keeps_the_open_ones(self) -> None:
        # given
        source, sent = _api(
            _Response(200, {"recommendations": [_item()], "nextPageToken": "next"}),
            _Response(200, {"recommendations": [_item(state="SUCCEEDED")]}),
        )

        # when
        found = source.recommendations(CALL)

        # then
        assert [item.monthly_saving for item in found] == [Money("EUR", 24.5)]
        assert found[0].last_refresh is not None and found[0].project == "111"
        assert sent[0]["url"].endswith(f"/{CALL.parent}/recommendations")
        assert sent[1]["pageToken"] == "next"

    def test_given_an_unattended_project_when_listing_the_organization_then_reads_its_number_from_the_target(
        self,
    ) -> None:
        item = _item(targetResources=["//cloudresourcemanager.googleapis.com/projects/222"], primaryImpact={})
        source, sent = _api(_Response(200, {"recommendations": [item]}))

        found = source.unattended_projects(PARENT)

        assert [(entry.project, entry.monthly_cost) for entry in found] == [("222", None)]
        assert UNATTENDED.id in sent[0]["url"] and "/locations/global/" in sent[0]["url"]

    @pytest.mark.parametrize(
        ("status", "body", "message"),
        [
            (403, {"error": {"message": "denied"}}, "recommender.computeInstanceIdleResourceRecommendations.list"),
            (
                403,
                {"error": {"message": "API has not been used", "details": [{"reason": "SERVICE_DISABLED"}]}},
                "enable recommender.googleapis.com there",
            ),
            (429, {"error": {"message": "Quota exceeded"}}, "quota exhausted"),
        ],
    )
    def test_given_an_error_when_listing_then_says_what_to_do(self, status, body, message) -> None:
        source, _ = _api(_Response(status, body))

        with pytest.raises(SourceUnavailableError, match=re.escape(message)):
            source.recommendations(CALL)


class TestCloudAssetResourceInventory:
    def test_given_projects_and_resources_when_listing_then_keeps_the_active_projects_and_their_resources(
        self,
    ) -> None:
        # given
        def project(number: str, project_id: str, state: str = "ACTIVE") -> SimpleNamespace:
            return SimpleNamespace(
                asset_type=PROJECT_ASSET_TYPE,
                project=f"projects/{number}",
                additional_attributes={"projectId": project_id},
                name=f"//cloudresourcemanager.googleapis.com/projects/{project_id}",
                organization="organizations/123456789012",
                state=state,
                location="global",
            )

        def resource(number: str, location: str) -> SimpleNamespace:
            return SimpleNamespace(asset_type=VM, project=f"projects/{number}", location=location)

        results = [project("111", "acme-dev"), project("333", "old", "DELETE_REQUESTED"), resource("111", "z1")]
        results += [resource("333", "z1")]
        asked: list[dict[str, Any]] = []

        # when
        found = CloudAssetResourceInventory(lambda request: asked.append(request) or results).inventory(
            "folders/42", [VM]
        )

        # then
        assert found.projects == {"111": "acme-dev"}
        assert found.resources == (Resource(VM, "111", "z1"),)
        assert found.organization == "organizations/123456789012"
        assert asked[0]["asset_types"] == [VM, PROJECT_ASSET_TYPE]

    def test_given_no_permission_when_listing_then_names_it(self) -> None:
        def search(request):
            raise Forbidden("denied")

        with pytest.raises(SourceUnavailableError, match=re.escape("cloudasset.assets.searchAllResources")):
            CloudAssetResourceInventory(search).inventory(PARENT, [VM])


class TestCommandAndTool:
    def _sources(self) -> dict[str, Any]:
        call = "projects/111/locations/global/recommenders/google.compute.address.IdleResourceRecommender"
        inventory = FakeResourceInventory(_inventory(Resource("compute.googleapis.com/Address", "111", "global")))
        recos = FakeRecommendationSource(
            {call: [_reco(ADDRESS_IDLE, saving=6.0)]}, unattended=[_reco(UNATTENDED, project="222", name="u1")]
        )
        return {"inventory": inventory, "recommendations": recos}

    def test_given_recommendations_when_running_with_json_then_prints_the_contract(self, monkeypatch) -> None:
        # given
        monkeypatch.setattr(cli, "services", partial(_fake_services, **self._sources()))

        # when
        result = CliRunner().invoke(cli.app, ["waste", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["monthly_savings"] == [{"currency": "EUR", "amount": 6.0}]
        assert payload["recommendations"][0]["console_url"].endswith("?project=acme-dev")
        assert [kind["name"] for kind in payload["by_kind"]] == ["idle", "unattended"]
        assert {"source", "scope", "collected_at", "complete", "saving_note", "rule", "not_checked"} <= payload.keys()

    def test_given_a_call_left_out_when_running_then_exits_partial(self, monkeypatch) -> None:
        monkeypatch.setattr(cli, "services", partial(_fake_services, **self._sources()))

        result = CliRunner().invoke(cli.app, ["waste", "--max-calls", "1"], env={"COLUMNS": "200"})

        assert result.exit_code == cli.PARTIAL_EXIT_CODE, result.output
        assert "Over budget" in result.output

    def test_given_recommendations_when_calling_the_tool_then_returns_them(self) -> None:
        # given
        sources = self._sources()
        server = build_server(lambda **kwargs: _fake_services(**sources, **kwargs), lambda: NOW)

        async def call():
            async with Client(server) as client:
                return await client.call_tool("find_waste", {"top": 1})

        # when
        result = anyio.run(call)

        # then
        assert result.is_error is False
        assert result.structured_content["recommendation_count"] == 2
        assert result.structured_content["recommendations_cut"] is True
