from __future__ import annotations

import re
from pathlib import Path

import pytest

from orbee.core.permissions import (
    CUSTOM_ROLE_ID,
    READER_PERMISSIONS,
    REQUIREMENTS,
    Check,
    CheckStatus,
    Target,
    evaluate,
    grant_commands,
)

ORG_SETUP = Path(__file__).parent.parent / "terraform" / "modules" / "org-setup" / "main.tf"


class TestEvaluate:
    def test_given_every_permission_held_when_evaluating_then_check_is_ok(self) -> None:
        # given
        requirement = REQUIREMENTS[Target.PARENT]

        # when
        check = evaluate(requirement, "organizations/1", requirement.permissions)

        # then
        assert (check.status, check.missing) == (CheckStatus.OK, ())

    def test_given_some_permissions_held_when_evaluating_then_lists_the_missing_ones(self) -> None:
        # when
        check = evaluate(REQUIREMENTS[Target.PARENT], "organizations/1", ["resourcemanager.projects.get"])

        # then
        assert check.status is CheckStatus.MISSING
        assert check.missing == (
            "bigquery.jobs.listAll",
            "cloudasset.assets.analyzeIamPolicy",
            "cloudasset.assets.searchAllIamPolicies",
            "cloudasset.assets.searchAllResources",
            "compute.projects.get",
            "logging.logEntries.list",
            "monitoring.timeSeries.list",
            "resourcemanager.folders.get",
        )
        assert check.nothing_held is False

    def test_given_no_permission_held_when_evaluating_then_flags_that_the_resource_may_not_exist(self) -> None:
        # when
        check = evaluate(REQUIREMENTS[Target.PROJECT], "projects/typo", [])

        # then
        assert check.nothing_held is True

    def test_given_check_error_when_reading_status_then_is_unknown(self) -> None:
        # when
        check = Check(REQUIREMENTS[Target.AUDIT_TABLE], "p.d.t", error="not found")

        # then
        assert (check.status, check.nothing_held) == (CheckStatus.UNKNOWN, False)


class TestGrantCommands:
    def test_given_missing_on_organization_when_fixing_then_creates_and_grants_the_custom_role(self) -> None:
        # given
        check = evaluate(REQUIREMENTS[Target.PARENT], "organizations/123", [])

        # when
        create, bind = grant_commands(check, "group:platform@example.com")

        # then
        assert create.startswith(f"gcloud iam roles create {CUSTOM_ROLE_ID} --organization=123")
        assert ",".join(READER_PERMISSIONS) in create
        assert bind == (
            "gcloud organizations add-iam-policy-binding 123 --member=group:platform@example.com "
            f"--role=organizations/123/roles/{CUSTOM_ROLE_ID}"
        )

    def test_given_missing_on_folder_when_fixing_then_grants_the_predefined_roles(self) -> None:
        # given
        check = evaluate(REQUIREMENTS[Target.PARENT], "folders/456", [])

        # when
        commands = grant_commands(check, "user:a@example.com")

        # then
        assert [command.split("--role=")[1] for command in commands] == [
            "roles/browser",
            "roles/logging.viewer",
            "roles/monitoring.viewer",
            "roles/cloudasset.viewer",
            "roles/compute.networkViewer",
            "roles/bigquery.resourceViewer",
        ]
        assert all(
            command.startswith("gcloud resource-manager folders add-iam-policy-binding 456") for command in commands
        )

    @pytest.mark.parametrize(
        ("target", "resource", "expected"),
        [
            # --- Case 1: a project named explicitly ---
            (
                Target.PROJECT,
                "projects/solis-dev",
                (
                    "gcloud projects add-iam-policy-binding solis-dev --member=M --role=roles/logging.viewer",
                    "gcloud projects add-iam-policy-binding solis-dev --member=M --role=roles/monitoring.viewer",
                ),
            ),
            # --- Case 2: the project hosting the audit dataset ---
            (
                Target.HOST_PROJECT,
                "projects/platform",
                ("gcloud projects add-iam-policy-binding platform --member=M --role=roles/bigquery.jobUser",),
            ),
            # --- Case 3: the audit table ---
            (
                Target.AUDIT_TABLE,
                "platform.orbee_audit.activity",
                (
                    "bq add-iam-policy-binding --member=M --role=roles/bigquery.dataViewer "
                    "platform:orbee_audit.activity",
                ),
            ),
        ],
    )
    def test_given_missing_permission_when_fixing_then_grants_the_predefined_roles(
        self, target: Target, resource: str, expected: tuple[str, ...]
    ) -> None:
        assert grant_commands(evaluate(REQUIREMENTS[target], resource, []), "M") == expected

    @pytest.mark.parametrize(
        "check",
        [
            # --- Case 1: nothing missing ---
            evaluate(REQUIREMENTS[Target.PROJECT], "projects/p", REQUIREMENTS[Target.PROJECT].permissions),
            # --- Case 2: the check could not run ---
            Check(REQUIREMENTS[Target.PROJECT], "projects/p", error="boom"),
        ],
    )
    def test_given_nothing_to_grant_when_fixing_then_returns_no_command(self, check: Check) -> None:
        assert grant_commands(check, "M") == ()


class TestReadOnlyContract:
    def test_given_every_requirement_when_listing_permissions_then_none_is_a_write(self) -> None:
        # given
        permissions = {p for requirement in REQUIREMENTS.values() for p in requirement.permissions}

        # then: bigquery.jobs.create runs queries; it writes nothing without tables.create/updateData
        writes = {p for p in permissions if re.search(r"\.(set|update|delete|create)\w*$", p)}
        assert writes == {"bigquery.jobs.create"}

    def test_given_org_setup_module_when_reading_its_custom_role_then_matches_the_reader_permissions(self) -> None:
        # given
        block = re.search(r"reader_permissions = \[(.*?)\]", ORG_SETUP.read_text(), re.S)

        # when
        terraform_permissions = tuple(re.findall(r'"([^"]+)"', block.group(1)))

        # then
        assert terraform_permissions == READER_PERMISSIONS
