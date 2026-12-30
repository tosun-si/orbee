<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/orbee-dark.svg">
  <img src="docs/assets/orbee.svg" alt="Orbee: a bee on an orbit" width="120">
</picture>

# Orbee

[![PyPI](https://img.shields.io/pypi/v/orbee)](https://pypi.org/project/orbee/)
[![Python](https://img.shields.io/pypi/pyversions/orbee)](https://pypi.org/project/orbee/)
[![CI](https://github.com/tosun-si/orbee/actions/workflows/ci.yml/badge.svg)](https://github.com/tosun-si/orbee/actions/workflows/ci.yml)
[![Docs](https://github.com/tosun-si/orbee/actions/workflows/docs.yml/badge.svg)](https://tosun-si.github.io/orbee/)
[![License](https://img.shields.io/pypi/l/orbee)](LICENSE)

**Understand your Google Cloud platform. Across projects. With context.**

📖 **Documentation: [tosun-si.github.io/orbee](https://tosun-si.github.io/orbee/)**

Orbee answers the questions a platform team asks every morning and during every incident,
across all the projects of an organization at once:

- What changed since yesterday, and who changed it?
- What failed last night on this team's projects?
- What happened to this service: what failed, and which change came right before?
- Who has access to this resource, is anything public or external, and can this person reach it, through which group?
- Which projects, people and queries make BigQuery cost the most?
- What runs for nothing: idle VMs, disks, IP addresses, oversized Cloud SQL, unattended projects?

Orbee is **read-only** and needs **no setup**: it reads the audit logs and the workload logs
Google already keeps in every project, and links every answer to its evidence in the Google
Cloud console.

Ask from a terminal (`orbee`) or from an AI agent: the MCP server and the Claude Code and
Antigravity plugins give Claude, Antigravity or any MCP client the same answers, with the same evidence.

> Status: alpha. `orbee brief`, `orbee incident`, `orbee changes`, `orbee failures` (Cloud Run, Cloud Composer, BigQuery, VPC Service Controls),
> `orbee access`, `orbee can`, `orbee bigquery-costs`, `orbee waste`, `orbee coverage`, the MCP server and the Claude Code and Antigravity plugins work end to end; see
> [the roadmap](docs/roadmap.md). A demo guide, commands and agent prompts:
> [orbee-demo](https://github.com/tosun-si/orbee-demo).

## Quick start

```bash
uv tool install orbee                           # or pipx install orbee; uvx orbee runs it without installing
gcloud auth application-default login

export ORBEE_PROJECT=my-platform-tools          # the project Orbee's API calls are billed to
export ORBEE_PARENT=organizations/123456789012  # or folders/456, or the organization number

orbee doctor                                    # which permissions you miss, and how to grant them
orbee changes --since 24h
orbee changes --since 7d -p solis-prd -p billing-prd
orbee changes --since 2h -o json                # with a console link to each log entry
orbee changes --since 200d -p solis-dev --method UpdateProject   # who renamed this project?
orbee changes --since 7d --actor alice@ --resource billing       # any case, substring
```

To upgrade the CLI and the plugins later: [Upgrade](https://tosun-si.github.io/orbee/start/installation/#upgrade).

### What changed: Admin Activity audit logs

```
organization / folder ──▶ Resource Manager: every active project, nested folders included
 ├── project A ┐
 ├── project B ├─ Cloud Logging, _Required bucket ──▶ orbee CLI / MCP
 └── project C ┘  (Admin Activity audit logs, kept 400 days by Google)
```

Every deployment, IAM binding and configuration change of the organization, its projects and the
organization or folder itself, with who made it. Read at the source, 50 projects per Cloud Logging
call: an 84-project organization answers in about 10 seconds over 24 hours. Entries that change
nothing (Apigee status heartbeats, Cloud SQL connections, operation polls) are left out: on a real
organization they are most of the log.

A project whose logs cannot be read is listed as unreachable, its changes unknown, and the
command exits with code `3`.

`--method`, `--resource` and `--actor` filter at the source, before `--limit`. Cloud Logging
still scans every entry of the window, one call after the other inside a call: Orbee reads 5
projects per call and long windows in time slices, 32 reads at a time, within the read quota (200
requests per minute per user, retried with a backoff). On an 84-project organization with Apigee,
a rare method over 200 days takes about 25 seconds.

#### Optional: the BigQuery audit source

```bash
orbee changes --source bigquery --since 30d     # or ORBEE_AUDIT_SOURCE=bigquery
```

The [`org-setup`](terraform/modules/org-setup) Terraform module exports the Admin Activity audit
logs of the whole organization to one partitioned BigQuery table through an aggregated log sink.
Use it to keep them beyond 400 days or to query them in SQL; a question is then one
partition-pruned query, bounded by `ORBEE_MAX_BYTES_BILLED`. It holds the entries from its setup
on, not before.

```hcl
module "orbee" {
  source = "git::https://github.com/tosun-si/orbee.git//terraform/modules/org-setup?ref=main"

  project_id        = "my-platform-tools"
  parent_type       = "organization"
  parent_id         = "123456789012"
  reader_members    = ["group:platform-team@example.com"]
  export_audit_logs = true
}
```

Applying it needs `roles/logging.configWriter`, the right to create a custom role and to grant
roles on the organization (or folder), and the rights to create a dataset and grant roles in
`project_id`. The sink creates its table with the first exported entry; set
`ORBEE_AUDIT_DATASET` to the `dataset_id` output when it is not `orbee_audit`.

The module also grants `reader_members` the **Orbee Reader** custom role on the organization (or
folder). Without `export_audit_logs` (the default), that role is all it creates: the access the
default Cloud Logging source needs, see [Permissions](#permissions).

### What failed: Cloud Run, Cloud Composer, BigQuery and VPC Service Controls

```bash
orbee failures --since 12h                        # every active project under ORBEE_PARENT
orbee failures -p solis-dev -p solis-prd --since 24h
orbee failures -p solis-prd -o json               # with a Logs Explorer link to each failure
orbee failures --since 7d --service cloud_run --kind request   # 5xx only
orbee failures --since 7d --service vpc_sc                      # requests a perimeter refused
```

Failures are read at the source, in Cloud Logging, project by project: nothing is copied. Orbee
keeps the `ERROR` entries of:

- **Cloud Run services**: 5xx requests grouped per status, container failures (crash, memory
  limit, startup probe) and application errors grouped per error line;
- **Cloud Run jobs**: errors grouped per execution;
- **Cloud Composer**: Airflow task errors grouped per task run (every attempt), broken DAGs and
  scheduler or triggerer errors;
- **BigQuery**: jobs that failed while running or were refused when submitted, grouped per error
  and per principal, from the Data Access audit logs BigQuery writes by default. A job logged in
  both audit formats is counted once;
- **VPC Service Controls**: requests a service perimeter refused, grouped per perimeter, reason,
  call and principal, from the Policy Denied audit log (always on). Dry-run violations, which
  refuse nothing, are left out.

Access is checked first (testIamPermissions), then projects are read in batches of 20 per Cloud
Logging call, 4 batches at a time: an 84-project organization is read in about 20 seconds over 7
days. When one noisy service fills `--limit`, its project keeps the most recent entries and is
reported as truncated, and the others are read again without it. A read refused by the Logging
quota is retried with a growing wait before its projects are reported unreachable.

A project Orbee cannot read is listed as unreachable, its failures unknown, and the command
exits with code `3`; when no project can be read, it fails with code `1`.

The 5xx of the Cloud Run services are also counted from their `request_count` metric in Cloud
Monitoring: exact where the log entries are cut at `--limit`, over the six weeks the metrics are kept.

### Morning brief: what to look at, per team

```bash
orbee brief                                  # last 24 h, the whole organization
orbee brief --owners owners.toml             # per team, and what no team owns
orbee brief --team payments --since 3d -o json
```

What failed (most entries first), what changed (per project and actor) and the **sensitive**
changes: IAM policies, service account keys, custom roles, organization policies, firewall rules,
project deletion, VPC Service Controls perimeters and access levels. Sensitive changes are grouped per actor, method and resource, people before
service accounts: a Terraform apply that rewrites a policy twenty times is one line.

Teams come from a TOML file ([example](docs/owners.example.toml)): a team owns whole projects, and
workloads inside shared projects. What no team owns is reported as `unassigned`, never dropped.
With `--team`, only its projects are read.

### What happened: one incident on one timeline

```bash
orbee incident -p solis-dev --workload checkout --since 24h   # the latest episode, its leads, who can reach it
orbee incident -p solis-dev --since 7d --at 2026-11-27T22:30  # the episode at that time
orbee incident -p solis-dev -o json                            # every episode with its top lead
orbee incident -p solis-dev --related secrets --since 3d       # also a project of shared secrets
orbee incident -p solis-dev --workload checkout -o html > incident.html  # the timeline, as a page
```

The failures of a project, or one workload, are split into episodes: more than 30 minutes without
an error starts a new one. The changes of the project are read once, and every change around the
start of an episode becomes a lead, ranked by a rule anyone can check:

- **strong**: changes the failing workload, at most 15 minutes before the first failure;
- **possible**: changes it earlier, changes another workload of the project just before (a
  dependency), or changes access, a secret, the network, a database or an API of the project;
- **excluded**: after the first failure, so it cannot have started it (a fix, a rollback).

Besides the project, the changes of the folders and organization above it are read, those of its
Shared VPC host, found by Orbee (Compute Engine), and those of the projects named with `--related`
(a project of shared secrets or databases): a change
there is possible when it is cross-cutting (network, IAM, secret, database, API, a VPC Service
Controls perimeter), unlikely
otherwise. Leads are hypotheses, never causes. For the failing Cloud Run services, the metrics
around the start come with them (Cloud Monitoring): requests, 5xx, p95 latency and instances before
and after the first failure, and when the 5xx began per the metrics. The answer lists where it read
the changes and what it did not check: other projects, CPU and memory. When a noisy outage fills the read limit, older
failures are read until a quiet period shows its start; when it stays cut, the start is marked
uncertain, bounded by the first failure of the window, and the changes are read from the window's start.

### Who has access: every IAM binding of the organization

```bash
orbee access --risky                            # public, owner/editor to a person, external members
orbee access --member alice@                    # everything alice holds, on any resource
orbee access --role roles/owner -o json         # every owner, with a console link to the IAM page
orbee access --resource billing --role storage  # who holds a storage role on the billing resources
```

One Cloud Asset Inventory search covers the organization (or folder), its folders, projects and
resources with a policy of their own: buckets, datasets, secrets, service accounts. Each binding
carries its risks: **public** (`allUsers`, `allAuthenticatedUsers`), **basic_role** (owner or
editor granted to a person or a group) and **external** (a user, group or domain outside the
organization's domain, or `ORBEE_INTERNAL_DOMAINS`). Bindings are direct: access through a
group's members or inherited from a parent is not expanded, so an empty answer for a member is
not proof that they have no access: ask `orbee can` for that. Who granted a binding, and when,
is `orbee changes --method SetIamPolicy`.

The command exits with code `3` when the bindings are cut at `--limit`. Cloud Asset Inventory is
billed and quota-checked on `ORBEE_PROJECT`: enable `cloudasset.googleapis.com` there.

### Can this person reach this resource: groups and parents expanded

```bash
orbee can alice@example.com projects/billing-prd
orbee can group:data@example.com //storage.googleapis.com/projects/_/buckets/exports -P storage.objects.get
```

Policy Analyzer expands the nested groups and the folders and organization above the resource,
and names each path: the role, where it is granted, the groups in between, its IAM condition.
The verdict never claims more than the analysis saw: **granted**, **conditional** (depends on an
IAM condition), **no path found** (allow policies only: deny policies are not evaluated), or
**unknown** when groups or policies could not be read, which is never reported as "no access".
Exits with `0` when granted, `3` when unknown or conditional, `4` when no path is found.

Policy Analyzer allows **20 queries per organization per day** without Security Command Center
Premium or Enterprise, shared by every Policy Analyzer tool: one question is one query. Expanding
a Google group needs `groups.read` in Google Workspace or Cloud Identity; a group Orbee cannot read
makes the answer unknown, with the group named.

### What BigQuery costs: projects, principals and jobs

```bash
orbee bigquery-costs --since 30d                 # the 10 costliest projects, principals and jobs
orbee bigquery-costs --since 7d --top 20 --region eu --region europe-west1
```

Reads `INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION`, one query per region, no setup: the query jobs
of every project, their bytes billed, slot-hours and an estimate in USD at the on-demand list
price ($6.25/TiB), stated as an estimate: it ignores the free tier, discounts, regional prices,
and reservations, paid in slots. The regions read are the locations of the organization's
datasets (Cloud Asset Inventory) plus the US and EU multi-regions, or those named with
`--region`. Each job links to its page in the console; the query text is never read. A region
that cannot be read is named and the command exits with `3`.

### What runs for nothing: idle, oversized, unattended

```bash
orbee waste                       # Google's open recommendations, the largest saving first
orbee waste --top 50 -o json
orbee waste --no-unattended --max-calls 200
```

Reads Google's recommendations from the Recommender API: idle VMs, disks, IP addresses, images
and Cloud SQL instances, oversized VMs, instance groups and Cloud SQL, the Cloud Run CPU
allocation, and unattended projects. The API answers one project, location and recommender at a
time and accepts no wildcard location, so Orbee asks only where Cloud Asset Inventory finds a
resource, at most `--max-calls` calls (90: the free read quota is 100 a minute); unattended
projects take one call on the organization. The saving is Google's estimate at list price, per
currency, ramped to a month; most recommendations carry none. Recommendations are to check, never
applied. A call denied or left out by the budget is named and the command exits with `3`. The
Recommender API needs to be on in `ORBEE_PROJECT` only: enable `recommender.googleapis.com` there.

### Coverage: where Orbee is blind

```bash
orbee coverage --since 7d
```

Lists every active project under `ORBEE_PARENT`, nested folders included, with the time of its
last change in the window (read project by project, or in one query with `--source bigquery`) and
whether its logs can be read. A project seen in the audit logs but
not listed (a folder you cannot browse), or whose logs cannot be read, is a blind spot: the
command exits with code `3`. A project without change in the window is quiet, not blind.

Every answer states its source, its scope, the time window and when it was collected. A source
Orbee cannot read is an error, never an empty answer.

### Doctor: what you miss, and how to grant it

```bash
orbee doctor --member group:platform-team@example.com
orbee doctor -p solis-dev -p solis-prd        # projects named one by one, without a parent
```

Checks, with `testIamPermissions`, every permission each source needs, and prints the commands
an administrator runs to grant what is missing. Orbee never grants anything itself. Exits with
code `3` when a permission is missing or could not be checked.

## Permissions

Every permission Orbee needs is a read. The list is the contract, short enough to review:

| Where | Permissions | For | Predefined alternative |
|---|---|---|---|
| Organization or folder (inherited) | `resourcemanager.projects.get`, `resourcemanager.folders.get`, `logging.logEntries.list`, `monitoring.timeSeries.list`, `cloudasset.assets.searchAllIamPolicies`, `cloudasset.assets.searchAllResources`, `cloudasset.assets.analyzeIamPolicy`, `compute.projects.get`, `bigquery.jobs.listAll`, 10 `recommender.*Recommendations.list` (idle, oversized, Cloud Run cost, unattended projects) | `access`, `bigquery-costs`, `brief`, `can`, `changes`, `coverage`, `failures`, `incident`, `waste` | `roles/browser` + `roles/logging.viewer` + `roles/monitoring.viewer` + `roles/cloudasset.viewer` + `roles/compute.networkViewer` + `roles/bigquery.resourceViewer` + `roles/recommender.viewer` |
| Each project, without a parent | `resourcemanager.projects.get`, `logging.logEntries.list`, `monitoring.timeSeries.list` | `changes -p`, `failures -p` | `roles/logging.viewer` + `roles/monitoring.viewer` |
| `ORBEE_PROJECT` | `bigquery.jobs.create` | `bigquery-costs`; `changes`, `coverage` with the BigQuery source | `roles/bigquery.jobUser` |
| Audit dataset (BigQuery source only) | `bigquery.tables.get`, `bigquery.tables.getData` | `changes`, `coverage` | `roles/bigquery.dataViewer` |

With the default Cloud Logging source, the first line is all Orbee needs, plus `bigquery.jobs.create`
for `orbee bigquery-costs` and the Recommender API on in `ORBEE_PROJECT` for `orbee waste`. `bigquery.jobs.listAll` lists the jobs of every principal, never their
results; `bigquery.jobs.create` runs queries; without `bigquery.tables.create` or `updateData` it cannot write a table. The
`org-setup` module creates the permissions of the first line as the **Orbee Reader**
custom role (`parent_reader_access = "custom_role"`, the default), or grants the predefined roles
(`"predefined_roles"`), or nothing (`"none"`) when access is granted project by project. Reading
every project's logs is the sensitive part: grant it on a folder, or project by project, when the
whole organization is too wide.

Granting these roles is the one step that writes, done once by an administrator: `orbee doctor`
prints the commands, and the `org-setup` module does it in Terraform (`export_audit_logs` left
off: the role and its bindings, nothing else).

## Claude Code plugin

The plugin bundles the MCP server and the `orbee` skill, which teaches the agent to pick the right
tool, narrow before widening, read every episode of an incident and keep the answer contract:

```
/plugin install orbee --marketplace tosun-si/orbee
```

Claude Code asks for the project (`ORBEE_PROJECT`) and the organization or folder (`ORBEE_PARENT`)
when the plugin is enabled; `claude plugin configure orbee` changes them. It runs `uvx orbee mcp`:
[uv](https://docs.astral.sh/uv/) must be installed. The skill alone, for other agents that read
[Agent Skills](https://agentskills.io), is [`skills/orbee`](skills/orbee/SKILL.md).

## Antigravity plugin

The same server and skill, for Antigravity CLI (`agy`) and the Antigravity IDE:

```bash
agy plugin install https://github.com/tosun-si/orbee
```

The plugin installs disabled until `ORBEE_PROJECT` and `ORBEE_PARENT` are set: in `agy`, `/plugin`,
select `orbee` and press Space; in the IDE, Customizations > Installed.

## MCP server

`orbee mcp` serves the same questions as read-only MCP tools over stdio: `list_changes`,
`list_failures`, `list_access`, `check_access`, `investigate_incident`, `morning_brief`, `coverage` and `doctor`, with the same `source` choice
as `--source`. Their
answers are sized for an agent's context: `list_failures` returns a summary per project and kind
then the 50 most recent groups with their first line (`detail` for full messages), and
`list_changes` takes an end (`until`) so an agent asks what changed in the hour before a failure,
not over the week. They return the same payloads as `-o json`, and the server instructions tell
the agent to keep the answer contract: state source, scope, window and collection time, treat
unreachable projects as unknown, and present a change near a failure as a hypothesis.

```bash
# Claude Code
claude mcp add orbee -e ORBEE_PROJECT=my-platform-tools \
  -e ORBEE_PARENT=organizations/123456789012 -- uvx orbee mcp
```

```bash
# Antigravity
agy mcp add orbee -e ORBEE_PROJECT=my-platform-tools \
  -e ORBEE_PARENT=organizations/123456789012 uvx orbee mcp
```

The server uses your Application Default Credentials, and reads its settings on the first tool
call: a missing setting comes back as a tool error naming the variable.

`investigate_incident` is also an [MCP App](https://modelcontextprotocol.io/extensions/apps/overview):
the clients that render MCP Apps (Antigravity App, Claude Desktop and claude.ai, VS Code with GitHub Copilot, Goose) show the incident page in the
conversation, the same page as `orbee incident -o html`. The others (Claude Code, the Antigravity
CLI and IDE) get the plain answer; the page is never put in the agent's context.

## Principles

- **Read-only.** No write to your platform.
- **Unknown is not healthy.** What Orbee cannot see is reported as such.
- **Observed, not guessed.** A change close to an incident is a lead to check, not a cause.
- **Evidence.** Every fact links back to its source.
- **Bounded cost.** Every read has a time window and a limit.
- **No copy by default.** Logs are read where Google keeps them; exporting them is opt-in.

## Development

```bash
cp .envrc.example .envrc && direnv allow
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## License

[Apache 2.0](LICENSE)
