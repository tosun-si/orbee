from __future__ import annotations

import json
from datetime import timedelta
from functools import partial
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from google.api_core.exceptions import PermissionDenied, ServiceUnavailable
from mcp.client import Client
from typer.testing import CliRunner

from orbee import cli, service
from orbee.adapters.cloud_asset import CloudAssetIamPolicySource, build_policy_query
from orbee.core.access import NO_ACCESS_FILTER, AccessFilter, Binding, Risk, risks
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from orbee.core.evidence import iam_page_url
from orbee.mcp import build_server
from tests.conftest import NOW, FakeIamPolicySource, make_binding
from tests.test_cli import _fake_services

PARENT = "organizations/123456789012"


def _clock():
    return NOW


class TestRisks:
    @pytest.mark.parametrize(
        ("member", "role", "expected"),
        [
            ("allUsers", "roles/storage.objectViewer", (Risk.PUBLIC,)),
            ("allAuthenticatedUsers", "roles/viewer", (Risk.PUBLIC,)),
            ("user:alice@example.com", "roles/owner", (Risk.BASIC_ROLE,)),
            ("group:devs@example.com", "roles/editor", (Risk.BASIC_ROLE,)),
            ("serviceAccount:ci@p.iam.gserviceaccount.com", "roles/editor", ()),
            ("user:bob@partner.io", "roles/viewer", (Risk.EXTERNAL,)),
            ("domain:partner.io", "roles/viewer", (Risk.EXTERNAL,)),
            ("user:carol@Example.com", "roles/viewer", ()),
        ],
    )
    def test_given_a_binding_when_assessing_then_flags_its_risks(self, member, role, expected) -> None:
        assert risks(make_binding(member, role), ["example.com"]) == expected

    def test_given_unknown_domains_when_assessing_then_does_not_guess_external(self) -> None:
        assert risks(make_binding("user:bob@partner.io"), []) == ()


class TestAccessFilter:
    def test_given_texts_in_any_case_when_matching_then_keeps_bindings_containing_all_of_them(self) -> None:
        binding = make_binding("user:alice@example.com", "roles/storage.admin")

        assert AccessFilter(member="ALICE", role="storage", resource="solis-dev").matches(binding)
        assert not AccessFilter(member="alice", role="owner").matches(binding)

    def test_given_a_blank_text_when_building_then_rejects_it(self) -> None:
        with pytest.raises(InvalidScopeError, match="role"):
            AccessFilter(role=" ")


class TestIamPageUrl:
    @pytest.mark.parametrize(
        ("project", "expected"),
        [
            ("solis-dev", "https://console.cloud.google.com/iam-admin/iam?project=solis-dev"),
            (None, "https://console.cloud.google.com/iam-admin/iam?organizationId=123456789012"),
        ],
    )
    def test_given_a_project_or_organization_binding_when_linking_then_opens_its_iam_page(
        self, project, expected
    ) -> None:
        assert iam_page_url(make_binding("user:a@example.com", project=project)) == expected

    def test_given_a_resource_binding_when_linking_then_has_no_iam_page(self) -> None:
        binding = Binding("//storage.googleapis.com/b", "storage.googleapis.com/Bucket", "p", "roles/x", "allUsers")

        assert iam_page_url(binding) is None


class TestListAccess:
    def test_given_bindings_when_listing_then_assesses_them_against_the_organization_domain(self) -> None:
        # given
        source = FakeIamPolicySource(
            [make_binding("user:alice@example.com"), make_binding("user:bob@partner.io")],
            domains=frozenset({"example.com"}),
        )

        # when
        report = service.list_access(PARENT, NO_ACCESS_FILTER, source=source, clock=_clock)

        # then
        assert [grant.risks for grant in report.grants] == [(), (Risk.EXTERNAL,)]
        assert (report.internal_domains, report.complete) == (frozenset({"example.com"}), True)

    def test_given_configured_domains_when_listing_then_they_replace_the_organization_one(self) -> None:
        # given
        source = FakeIamPolicySource([make_binding("user:bob@partner.io")], domains=frozenset({"example.com"}))

        # when
        report = service.list_access(
            PARENT, NO_ACCESS_FILTER, source=source, clock=_clock, internal_domains=["example.com", "Partner.io"]
        )

        # then
        assert report.grants[0].risks == ()

    def test_given_risky_only_when_listing_then_keeps_the_bindings_with_a_risk(self) -> None:
        source = FakeIamPolicySource([make_binding("user:a@example.com"), make_binding("allUsers")])

        report = service.list_access(PARENT, NO_ACCESS_FILTER, risky_only=True, source=source, clock=_clock)

        assert [grant.binding.member for grant in report.grants] == ["allUsers"]

    def test_given_more_bindings_than_limit_when_listing_then_marks_the_report_truncated(self) -> None:
        source = FakeIamPolicySource([make_binding(f"user:u{i}@example.com") for i in range(3)])

        report = service.list_access(PARENT, NO_ACCESS_FILTER, limit=2, source=source, clock=_clock)

        assert (len(report.grants), report.truncated, report.complete) == (2, True, False)

    def test_given_unavailable_source_when_listing_then_raises_instead_of_reporting_no_access(self) -> None:
        with pytest.raises(SourceUnavailableError):
            service.list_access(PARENT, NO_ACCESS_FILTER, source=FakeIamPolicySource(unavailable=True), clock=_clock)


def _result(resource: str, project: str, bindings: list[tuple[str, list[str]]], condition: Any = None):
    return SimpleNamespace(
        resource=resource,
        asset_type="cloudresourcemanager.googleapis.com/Project",
        project=project,
        policy=SimpleNamespace(
            bindings=[SimpleNamespace(role=role, members=members, condition=condition) for role, members in bindings]
        ),
    )


def _source(results: list[Any] | None = None, error: Exception | None = None, domain: Any = "example.com"):
    requests: list[dict[str, Any]] = []

    def search(request: dict[str, Any]):
        requests.append(request)
        if error:
            raise error
        return iter(results or [])

    def organization_domain(parent: str):
        if isinstance(domain, Exception):
            raise domain
        return domain

    source = CloudAssetIamPolicySource(search, lambda: [("111", "solis-dev")], organization_domain)
    return source, requests


class TestCloudAssetIamPolicySource:
    def test_given_a_filter_when_building_the_query_then_searches_members_roles_and_resources(self) -> None:
        query = build_policy_query(AccessFilter(member="alice@", role="roles/owner", resource="solis"))

        assert query == 'policy:"alice@" AND policy:"roles/owner" AND resource:"solis"'

    def test_given_policies_when_searching_then_returns_one_binding_per_member_with_the_project_id(self) -> None:
        # given
        results = [
            _result(
                "//cloudresourcemanager.googleapis.com/projects/solis-dev",
                "projects/111",
                [("roles/viewer", ["user:a@example.com", "group:g@example.com"])],
            )
        ]
        source, requests = _source(results)

        # when
        bindings = source.search_bindings(PARENT, NO_ACCESS_FILTER, limit=10)

        # then
        assert [(binding.member, binding.project_id) for binding in bindings] == [
            ("user:a@example.com", "solis-dev"),
            ("group:g@example.com", "solis-dev"),
        ]
        assert requests[0]["scope"] == PARENT

    def test_given_a_policy_matching_on_another_binding_when_searching_then_keeps_only_matching_bindings(
        self,
    ) -> None:
        # given: the search returns whole policies, the filter applies per binding
        results = [
            _result("//r", "projects/111", [("roles/owner", ["user:a@example.com"]), ("roles/viewer", ["user:b@x.io"])])
        ]
        source, _ = _source(results)

        # when
        bindings = source.search_bindings(PARENT, AccessFilter(role="owner"), limit=10)

        # then
        assert [binding.member for binding in bindings] == ["user:a@example.com"]

    def test_given_a_conditional_binding_when_searching_then_keeps_its_condition(self) -> None:
        condition = SimpleNamespace(title="until 2027", expression="request.time < ...")
        source, _ = _source([_result("//r", "", [("roles/viewer", ["user:a@example.com"])], condition)])

        [binding] = source.search_bindings(PARENT, NO_ACCESS_FILTER, limit=10)

        assert (binding.condition, binding.project_id) == ("until 2027", None)

    def test_given_a_resource_returned_under_two_asset_types_when_searching_then_reports_its_bindings_once(
        self,
    ) -> None:
        # given
        policy = [("roles/cloudfunctions.invoker", ["allUsers"])]
        source, _ = _source([_result("//cloudfunctions/f", "projects/111", policy)] * 2)

        # when
        bindings = source.search_bindings(PARENT, NO_ACCESS_FILTER, limit=10)

        # then
        assert len(bindings) == 1

    def test_given_more_bindings_than_limit_when_searching_then_stops_at_the_limit(self) -> None:
        source, _ = _source([_result("//r", "projects/111", [("roles/viewer", [f"user:u{i}@x.io" for i in range(5)])])])

        assert len(source.search_bindings(PARENT, NO_ACCESS_FILTER, limit=3)) == 3

    def test_given_no_permission_when_searching_then_names_the_permission_to_grant(self) -> None:
        source, _ = _source(error=PermissionDenied("denied"))

        with pytest.raises(SourceUnavailableError, match="searchAllIamPolicies"):
            source.search_bindings(PARENT, NO_ACCESS_FILTER, limit=10)

    def test_given_the_organization_cannot_be_read_when_asking_domains_then_none_are_known(self) -> None:
        source, _ = _source(domain=ServiceUnavailable("down"))

        assert source.internal_domains(PARENT) == frozenset()


class TestAccessCommand:
    def test_given_risky_bindings_when_running_with_json_then_prints_them_with_evidence(self, monkeypatch) -> None:
        # given
        iam = FakeIamPolicySource([make_binding("user:a@example.com", "roles/owner"), make_binding("user:b@x.io")])
        monkeypatch.setattr(cli, "services", partial(_fake_services, iam=iam))

        # when
        result = CliRunner().invoke(cli.app, ["access", "--role", "owner", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        [binding] = payload["bindings"]
        assert (binding["member"], binding["risks"]) == ("user:a@example.com", ["basic_role"])
        assert binding["evidence_url"] == "https://console.cloud.google.com/iam-admin/iam?project=solis-dev"
        assert payload["filter"]["role"] == "owner"

    def test_given_bindings_cut_at_limit_when_running_then_warns_and_exits_3(self, monkeypatch) -> None:
        # given
        iam = FakeIamPolicySource([make_binding(f"user:u{i}@example.com") for i in range(3)])
        monkeypatch.setattr(cli, "services", partial(_fake_services, iam=iam))

        # when
        result = CliRunner().invoke(cli.app, ["access", "--limit", "2"], env={"COLUMNS": "200"})

        # then
        assert result.exit_code == cli.PARTIAL_EXIT_CODE, result.output
        assert "Cut at --limit" in result.output
        assert "external members not assessed" in result.output


class TestListAccessTool:
    def test_given_bindings_when_calling_then_returns_them_with_the_answer_contract(self) -> None:
        # given
        iam = FakeIamPolicySource([make_binding("allUsers", "roles/storage.objectViewer")])
        server = build_server(lambda **kwargs: _fake_services(iam=iam, **kwargs), lambda: NOW + timedelta(0))

        async def call():
            async with Client(server) as client:
                return await client.call_tool("list_access", {"risky_only": True})

        # when
        result = anyio.run(call)

        # then
        assert result.is_error is False
        payload = result.structured_content
        assert (payload["parent"], payload["complete"]) == (PARENT, True)
        assert payload["bindings"][0]["risks"] == ["public"]
