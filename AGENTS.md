<!-- agents-md-manager:start — managed section, do not edit by hand -->
# Orbee — Project context

> Project-level context for AI coding agents (GitHub Copilot, Claude Code,
> Cursor…). **Conventions live in the referenced skills; this file only holds what
> is NOT in a skill and NOT derivable from code.**

## Identity

- **Domain**: GCP platform engineering (open source)
- **Project**: orbee — github.com/tosun-si/orbee
- **Purpose**: read-only, cross-project view of a Google Cloud organization: what changed, what failed, who has access, with evidence
- **Repo layout**: single Python package at the root, Terraform modules under `terraform/modules/`, the Agent Skill under `skills/orbee/`, the Claude Code plugin and its marketplace under `.claude-plugin/` (repo root = plugin root), the Starlight docs under `website/` (GitHub Pages)
- **Releases**: bump `pyproject.toml` and `.claude-plugin/plugin.json` (version and the pinned `uvx orbee@X.Y.Z`) in the same commit and tag it right away: the marketplace serves the plugin from `main`, a pin ahead of PyPI breaks installs (checked by `.github/scripts/check-versions.sh` in the Plugin and Release workflows)

## Conventions — source of truth (referenced, NOT copied)

- `python-hexagonal-flat` — core / ports / service / adapters / wiring, structural fakes
- `unit-test-given-when-then` — test names and bodies
- `python-uv-direnv` / `direnv-local-env` — uv venv and `.envrc`
- `commit-open-source` — commit messages
- `tag-opensource` — releases and PyPI Trusted Publishing

## Project specifics (not in any skill, not derivable from code)

- **Open core**: this repo is the full self-hostable product (multi-project included). The managed SaaS lives in a separate private repo under the groupbees org and depends on the published `orbee` package, never on a fork. Anything SaaS-only (hosting, Slack/Teams bot, incident memory, multi-tenancy, SSO) stays out of this repo, as do pricing and business-model notes.
- **Read-only, always**: no adapter may write to the customer platform.
- **Answer contract**: every answer states source, scope, window and collection time; an unreadable source is an error, never an empty or healthy result; correlations are hypotheses, never causes.
- **Store events, not telemetry**: audit logs and inventory go to the customer's BigQuery via the `org-setup` module; metrics and logs are queried at the source, never copied.
- **GCP projects**: none yet (demo target: Solis dev / prd)
<!-- agents-md-manager:end -->

<!-- Free zone — add durable, project-specific notes below. -->
<!-- Keep code-derivable facts (structure, deps, schedule) OUT. -->
