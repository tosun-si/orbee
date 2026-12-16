from __future__ import annotations

import json
from datetime import timedelta
from functools import partial
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from google.api_core.exceptions import PermissionDenied, ResourceExhausted
from mcp.client import Client
from typer.testing import CliRunner

from orbee import cli, service
from orbee.adapters.policy_analyzer import PolicyAnalyzerAccessSource
from orbee.core.effective_access import (
    AccessAnalysis,
    AccessCheck,
    AccessPath,
    Verdict,
    answer,
    group_chain,
    parse_principal,
    parse_resource,
    verdict,
)
from orbee.core.errors import InvalidScopeError, SourceUnavailableError
from orbee.mcp import build_server
from tests.conftest import NOW, FakeAccessAnalyzer
from tests.test_cli import _fake_services

PARENT = "organizations/123456789012"
PROJECT = "//cloudresourcemanager.googleapis.com/projects/solis-dev"
ORG = "//cloudresourcemanager.googleapis.com/organizations/123456789012"
ALICE = "user:alice@example.com"


def _clock():
    return NOW


def _path(**overrides: Any) -> AccessPath:
    values: dict[str, Any] = {
        "granted_on": PROJECT,
        "role": "roles/viewer",
        "member": ALICE,
        "accesses": ("roles/viewer",),
    }
    return AccessPath(**{**values, **overrides})


def _check(*paths: AccessPath, fully_explored: bool = True, gaps: tuple[str, ...] = ()) -> AccessCheck:
    return AccessCheck(
        source="fake",
        scope=PARENT,
        principal=ALICE,
        resource=PROJECT,
        permissions=(),
        collected_at=NOW,
        analysis=AccessAnalysis(paths=paths, fully_explored=fully_explored, gaps=gaps),
    )


class TestParsing:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("alice@example.com", ALICE),
            ("ci@p.iam.gserviceaccount.com", "serviceAccount:ci@p.iam.gserviceaccount.com"),
            (" group:devs@example.com ", "group:devs@example.com"),
            ("domain:example.com", "domain:example.com"),
        ],
    )
    def test_given_a_principal_when_parsing_then_gives_it_its_type(self, value, expected) -> None:
        assert parse_principal(value) == expected

    @pytest.mark.parametrize("value", ["", "alice", "robot:alice@example.com", "user:"])
    def test_given_an_invalid_principal_when_parsing_then_rejects_it(self, value) -> None:
        with pytest.raises(InvalidScopeError):
            parse_principal(value)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("projects/solis-dev", PROJECT),
            ("organizations/123456789012", ORG),
            ("//storage.googleapis.com/projects/_/buckets/b", "//storage.googleapis.com/projects/_/buckets/b"),
        ],
    )
    def test_given_a_resource_when_parsing_then_gives_its_full_name(self, value, expected) -> None:
        assert parse_resource(value) == expected

    @pytest.mark.parametrize("value", ["solis-dev", "projects/", "gs://bucket"])
    def test_given_an_invalid_resource_when_parsing_then_rejects_it(self, value) -> None:
        with pytest.raises(InvalidScopeError, match="full resource name"):
            parse_resource(value)


class TestGroupChain:
    def test_given_nested_groups_when_chaining_then_runs_from_the_binding_member_to_the_principal(self) -> None:
        # given: the analyzer names nodes with or without their type
        edges = [("group:platform@example.com", "group:sre@example.com"), ("sre@example.com", "alice@example.com")]

        # when
        chain = group_chain("group:platform@example.com", ALICE, edges)

        # then
        assert chain == ("group:platform@example.com", "group:sre@example.com")

    def test_given_the_principal_itself_when_chaining_then_the_chain_is_empty(self) -> None:
        assert group_chain(ALICE, ALICE, []) == ()

    def test_given_no_edge_to_the_principal_when_chaining_then_there_is_no_chain(self) -> None:
        assert group_chain("group:other@example.com", ALICE, [("group:other@example.com", "user:bob@x.io")]) is None


class TestVerdict:
    @pytest.mark.parametrize(
        ("paths", "fully_explored", "expected"),
        [
            ((_path(),), False, Verdict.GRANTED),
            ((_path(condition="office hours", condition_met=True),), True, Verdict.GRANTED),
            ((_path(condition="office hours"),), True, Verdict.CONDITIONAL),
            ((_path(condition="expired", condition_met=False),), True, Verdict.NO_PATH_FOUND),
            ((), True, Verdict.NO_PATH_FOUND),
            ((), False, Verdict.UNKNOWN),
            ((_path(condition="expired", condition_met=False),), False, Verdict.UNKNOWN),
        ],
    )
    def test_given_paths_when_deciding_then_never_says_no_path_from_a_partial_analysis(
        self, paths, fully_explored, expected
    ) -> None:
        assert verdict(AccessAnalysis(paths=paths, fully_explored=fully_explored)) is expected

    def test_given_an_inherited_path_through_a_group_when_answering_then_names_the_parent_and_the_group(self) -> None:
        check = _check(
            _path(
                granted_on=ORG,
                role="roles/owner",
                member="group:sre@example.com",
                via_groups=("group:sre@example.com",),
            )
        )

        assert answer(check) == (
            f"{ALICE} has a role on projects/solis-dev: roles/owner granted on organizations/123456789012 "
            "(inherited) through group:sre@example.com."
        )

    def test_given_several_granting_paths_when_answering_then_counts_the_others(self) -> None:
        check = _check(_path(), _path(role="roles/editor"), _path(role="roles/owner", condition="x"))

        assert answer(check).endswith("roles/viewer granted on projects/solis-dev (and 1 other path).")

    def test_given_a_partial_analysis_without_path_when_answering_then_says_it_proves_nothing(self) -> None:
        text = answer(_check(fully_explored=False, gaps=("group:sre@example.com: permission denied",)))

        assert text.startswith("Unknown: no path found")
        assert "permission denied" in text
        assert "does not prove" in text


def _response(results: list[Any], fully_explored: bool = True, errors: list[Any] | None = None) -> Any:
    main = SimpleNamespace(analysis_results=results, fully_explored=fully_explored, non_critical_errors=errors or [])
    return SimpleNamespace(main_analysis=main, fully_explored=fully_explored)


_OK = SimpleNamespace(code=0, cause="")


def _result(
    attached: str,
    role: str,
    members: list[str],
    edges: list[tuple[str, str]] = (),
    identities: list[Any] = (),
    evaluation: int = 0,
    condition: Any = None,
) -> Any:
    return SimpleNamespace(
        attached_resource_full_name=attached,
        iam_binding=SimpleNamespace(role=role, members=members, condition=condition),
        identity_list=SimpleNamespace(
            identities=list(identities) or [SimpleNamespace(name=ALICE, analysis_state=_OK)],
            group_edges=[SimpleNamespace(source_node=a, target_node=b) for a, b in edges],
        ),
        access_control_lists=[
            SimpleNamespace(
                resources=[SimpleNamespace(full_resource_name=PROJECT)],
                accesses=[SimpleNamespace(role=role, permission="", analysis_state=_OK)],
                condition_evaluation=SimpleNamespace(evaluation_value=evaluation),
            )
        ],
    )


def _analyzer(response: Any = None, error: Exception | None = None):
    requests: list[dict[str, Any]] = []

    def analyze(request: dict[str, Any]):
        requests.append(request)
        if error:
            raise error
        return response

    return PolicyAnalyzerAccessSource(analyze), requests


class TestPolicyAnalyzerAccessSource:
    def test_given_a_question_when_analyzing_then_asks_one_query_with_groups_expanded(self) -> None:
        # given
        source, requests = _analyzer(_response([]))

        # when
        source.analyze(PARENT, ALICE, PROJECT, ["storage.objects.get"])

        # then
        [request] = requests
        query = request["analysis_query"]
        assert (query["scope"], query["identity_selector"], query["resource_selector"]) == (
            PARENT,
            {"identity": ALICE},
            {"full_resource_name": PROJECT},
        )
        assert query["options"] == {"expand_groups": True, "output_group_edges": True}
        assert query["access_selector"] == {"permissions": ["storage.objects.get"]}

    def test_given_an_inherited_binding_through_nested_groups_when_analyzing_then_gives_the_path(self) -> None:
        # given
        result = _result(
            ORG,
            "roles/editor",
            ["group:platform@example.com", "user:bob@example.com"],
            edges=[("group:platform@example.com", "group:sre@example.com"), ("group:sre@example.com", ALICE)],
        )
        source, _ = _analyzer(_response([result]))

        # when
        analysis = source.analyze(PARENT, ALICE, PROJECT, [])

        # then
        [path] = analysis.paths
        assert (path.granted_on, path.role, path.member) == (ORG, "roles/editor", "group:platform@example.com")
        assert path.via_groups == ("group:platform@example.com", "group:sre@example.com")
        assert (path.condition, path.condition_met, analysis.fully_explored) == (None, None, True)

    def test_given_a_domain_member_when_analyzing_then_names_the_domain(self) -> None:
        source, _ = _analyzer(_response([_result(PROJECT, "roles/viewer", ["domain:example.com"])]))

        [path] = source.analyze(PARENT, ALICE, PROJECT, []).paths

        assert (path.member, path.via_groups) == ("domain:example.com", ())

    def test_given_a_condition_evaluated_false_when_analyzing_then_marks_it_not_met(self) -> None:
        condition = SimpleNamespace(title="until 2025", expression="request.time < ...")
        source, _ = _analyzer(_response([_result(PROJECT, "roles/viewer", [ALICE], evaluation=2, condition=condition)]))

        [path] = source.analyze(PARENT, ALICE, PROJECT, []).paths

        assert (path.condition, path.condition_met) == ("until 2025", False)

    def test_given_groups_it_cannot_read_when_analyzing_then_reports_them_as_gaps(self) -> None:
        # given
        denied = SimpleNamespace(code=7, cause="no groups.read on the group")
        result = _result(
            PROJECT,
            "roles/viewer",
            ["group:hidden@example.com"],
            identities=[SimpleNamespace(name="group:hidden@example.com", analysis_state=denied)],
        )
        error = SimpleNamespace(code=7, cause="some folders could not be read")
        source, _ = _analyzer(_response([result], fully_explored=False, errors=[error]))

        # when
        analysis = source.analyze(PARENT, ALICE, PROJECT, [])

        # then
        assert analysis.fully_explored is False
        assert analysis.gaps == (
            "some folders could not be read",
            "group:hidden@example.com: no groups.read on the group",
        )

    def test_given_the_daily_quota_used_up_when_analyzing_then_says_nothing_is_concluded(self) -> None:
        source, _ = _analyzer(error=ResourceExhausted("quota"))

        with pytest.raises(SourceUnavailableError, match=r"20 analyses per organization per day.*Nothing is concluded"):
            source.analyze(PARENT, ALICE, PROJECT, [])

    def test_given_no_permission_when_analyzing_then_names_the_permissions_to_grant(self) -> None:
        source, _ = _analyzer(error=PermissionDenied("denied"))

        with pytest.raises(SourceUnavailableError, match="analyzeIamPolicy"):
            source.analyze(PARENT, ALICE, PROJECT, [])


class TestCheckAccess:
    def test_given_a_bare_email_and_a_project_when_checking_then_asks_the_analyzer_once_with_full_names(
        self,
    ) -> None:
        # given
        analyzer = FakeAccessAnalyzer(AccessAnalysis(paths=(_path(),), fully_explored=True))

        # when
        check = service.check_access(
            PARENT,
            "alice@example.com",
            "projects/solis-dev",
            [" storage.objects.get", "storage.objects.get"],
            analyzer=analyzer,
            clock=_clock,
        )

        # then
        assert analyzer.queries == [(PARENT, ALICE, PROJECT, ("storage.objects.get",))]
        assert (check.verdict, check.collected_at, check.source) == (Verdict.GRANTED, NOW, "fake access analyzer")

    def test_given_an_invalid_resource_when_checking_then_spends_no_query(self) -> None:
        analyzer = FakeAccessAnalyzer()

        with pytest.raises(InvalidScopeError):
            service.check_access(PARENT, ALICE, "solis-dev", analyzer=analyzer, clock=_clock)
        assert analyzer.queries == []


class TestCanCommand:
    def test_given_an_inherited_path_when_running_with_json_then_prints_it_with_its_evidence(self, monkeypatch) -> None:
        # given
        path = _path(granted_on=ORG, member="group:sre@example.com", via_groups=("group:sre@example.com",))
        analyzer = FakeAccessAnalyzer(AccessAnalysis(paths=(path,), fully_explored=True))
        monkeypatch.setattr(cli, "services", partial(_fake_services, analyzer=analyzer))

        # when
        result = CliRunner().invoke(cli.app, ["can", "alice@example.com", "projects/solis-dev", "-o", "json"])

        # then
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert (payload["verdict"], payload["scope"]) == ("granted", PARENT)
        [found] = payload["paths"]
        assert (found["inherited"], found["via_groups"]) == (True, ["group:sre@example.com"])
        assert found["evidence_url"] == "https://console.cloud.google.com/iam-admin/iam?organizationId=123456789012"
        assert any("deny policies" in limit for limit in payload["not_checked"])

    @pytest.mark.parametrize(
        ("analysis", "exit_code", "shown"),
        [
            (AccessAnalysis(paths=(), fully_explored=True), cli.NO_PATH_EXIT_CODE, "No path found"),
            (AccessAnalysis(paths=(), fully_explored=False), cli.PARTIAL_EXIT_CODE, "does not prove"),
            (
                AccessAnalysis(paths=(_path(condition="office hours"),), fully_explored=True),
                cli.PARTIAL_EXIT_CODE,
                "depends on the request",
            ),
        ],
    )
    def test_given_no_proven_access_when_running_then_exits_non_zero_and_says_why(
        self, monkeypatch, analysis, exit_code, shown
    ) -> None:
        monkeypatch.setattr(cli, "services", partial(_fake_services, analyzer=FakeAccessAnalyzer(analysis)))

        result = CliRunner().invoke(cli.app, ["can", ALICE, "projects/solis-dev"], env={"COLUMNS": "300"})

        assert result.exit_code == exit_code, result.output
        assert shown in result.output

    def test_given_the_quota_used_up_when_running_then_fails_instead_of_answering(self, monkeypatch) -> None:
        analyzer = FakeAccessAnalyzer(error="the Policy Analyzer quota is used up")
        monkeypatch.setattr(cli, "services", partial(_fake_services, analyzer=analyzer))

        result = CliRunner().invoke(cli.app, ["can", ALICE, "projects/solis-dev"])

        assert result.exit_code == 1
        assert "quota is used up" in result.output


class TestCheckAccessTool:
    def test_given_a_partial_analysis_when_calling_then_answers_unknown_with_the_contract(self) -> None:
        # given
        analyzer = FakeAccessAnalyzer(AccessAnalysis(paths=(), fully_explored=False, gaps=("groups not readable",)))
        server = build_server(lambda **kwargs: _fake_services(analyzer=analyzer, **kwargs), lambda: NOW + timedelta(0))

        async def call():
            async with Client(server) as client:
                return await client.call_tool(
                    "check_access", {"principal": "alice@example.com", "resource": "projects/solis-dev"}
                )

        # when
        result = anyio.run(call)

        # then
        assert result.is_error is False
        payload = result.structured_content
        assert (payload["verdict"], payload["fully_explored"], payload["gaps"]) == (
            "unknown",
            False,
            ["groups not readable"],
        )
        assert (payload["source"], payload["scope"]) == ("fake access analyzer", PARENT)
        assert payload["collected_at"]
