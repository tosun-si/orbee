---
title: CLI
description: Every orbee command and option.
---

Every command takes `-o json` (`--output json`) for the same answer as JSON, with evidence links.
Windows are written `30m`, `24h` or `7d`.

## orbee brief

What failed, what changed and the sensitive changes, per team.

| Option | Default | |
|---|---|---|
| `--since` | `24h` | look-back window |
| `--owners` | `ORBEE_OWNERS` | TOML file of teams, their projects and workloads |
| `--team` | every team | only this team: only its projects are read |

## orbee incident

What failed, what changed just before, and which changes are leads, on one timeline.

| Option | Default | |
|---|---|---|
| `-p`, `--project` | required | the project where it fails |
| `--workload` | all | only this workload: a Cloud Run service or job, a Composer environment |
| `--since` | `24h` | how far back to look for failures |
| `--lookback` | `1h` | how far before the start of an episode to look for changes |
| `--at` | latest | investigate the episode at this time: UTC, or with an offset (`2026-12-20T10:29:37Z`, `+01:00`); a time copied from an answer picks its episode |
| `--related` | none | also read the changes of this project (repeatable): shared secrets or databases; the Shared VPC host is found and read on its own |

## orbee failures

| Option | Default | |
|---|---|---|
| `-p`, `--project` | every project under `ORBEE_PARENT` | project ID (repeatable) |
| `--since` | `24h` | look-back window |
| `--service` | all | `cloud_run`, `bigquery`, `composer` or `vpc_sc` |
| `--kind` | all | `request` (5xx), `container`, `application`, `job_execution`, `job`, `denied`, `task`, `dag_import`, `component` |
| `--workload` | all | workloads (service, job, environment, principal) containing this text |
| `--limit` | `500` | maximum error entries read per project |

## orbee changes

| Option | Default | |
|---|---|---|
| `--since` | `24h` | look-back window |
| `-p`, `--project` | the parent and every project under it | project ID (repeatable) |
| `--method` | all | methods containing this text: `UpdateProject`, `SetIamPolicy` |
| `--resource` | all | resource names containing this text |
| `--actor` | all | principals containing this text: `alice@` |
| `--limit` | `200` | maximum number of changes shown |
| `--source` | `logging` | `logging` (Cloud Logging, 400 days) or `bigquery` ([BigQuery source](../bigquery-source/)) |

## orbee access

| Option | Default | |
|---|---|---|
| `--member` | all | members containing this text: `alice@`, `group:platform`, `allUsers` |
| `--role` | all | roles containing this text: `roles/owner`, `storage` |
| `--resource` | all | resources containing this text: a project, bucket or dataset |
| `--risky` | off | only bindings with a risk: public, basic role to a person, external |
| `--limit` | `5000` | maximum number of bindings read |

## orbee can

`orbee can PRINCIPAL RESOURCE`: `PRINCIPAL` is `user:`, `group:`, `serviceAccount:`, or a bare
email; `RESOURCE` is `projects/<id>`, `folders/<n>`, `organizations/<n>` or a full resource name
(`//storage.googleapis.com/projects/_/buckets/<bucket>`).

| Option | Default | |
|---|---|---|
| `--permission`, `-P` | any role | only this permission, repeatable: `storage.objects.get` |

Exits with `0` when granted, `3` when unknown or conditional, `4` when no path is found. One run
is one Policy Analyzer query: 20 per organization per day.

## orbee bigquery-costs

| Option | Default | |
|---|---|---|
| `--since` | `30d` | look-back window, up to 180 days |
| `--top` | `10` | projects, principals and jobs listed |
| `--region` | dataset locations, plus `eu` and `us` | read this region, repeatable: `eu`, `europe-west1` |

Exits with `3` when a region could not be read: its cost is missing from every figure.

## orbee waste

| Option | Default | |
|---|---|---|
| `--max-calls` | `90` | Recommender calls at most; the free read quota is 100 a minute |
| `--unattended` / `--no-unattended` | on | read the unattended projects too (one call on the organization) |
| `--top` | `20` | recommendations listed in the table |

Exits with `3` when a call was denied, failed or left out by `--max-calls`.

## orbee coverage

| Option | Default | |
|---|---|---|
| `--since` | `7d` | window for the last change of each project |
| `--source` | `logging` | where to read the audit logs |

## orbee doctor

| Option | Default | |
|---|---|---|
| `-p`, `--project` | `ORBEE_PARENT` | check this project instead (repeatable) |
| `--member` | `MEMBER` | principal to grant in the printed commands: `group:platform@example.com` |
| `--source` | `logging` | `bigquery` also checks the dataset and its project |

## orbee mcp

Serves the same questions as MCP tools over stdio. See [MCP server](../../agents/mcp-server/).

## Exit codes

| Code | Means |
|---|---|
| `0` | complete answer |
| `1` | error: invalid argument, missing setting, no source readable |
| `3` | partial answer: a project unreachable, a read cut at its limit, a blind spot, a permission missing |
