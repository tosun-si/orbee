---
title: MCP tools
description: The read-only tools of the Orbee MCP server and their parameters.
---

Every tool is read-only (`readOnlyHint`) and returns the [answer contract](../answer-contract/)
with its facts.

## morning_brief

What failed, what changed and the sensitive changes since `since`, per team of the ownership file
(`ORBEE_OWNERS`), or for the whole organization without one.

| Parameter | Default | |
|---|---|---|
| `since` | `24h` | window ending now |
| `team` | every team | only this team |
| `max_failures` | `10` | failure groups shown per team |

Returns `teams` (each with `top_failures`, `changes_per_project`, `top_actors` and `sensitive`
groups, people first), `quiet_teams`, `sensitive_rule`, and the contract fields.

## investigate_incident

One incident in one call: the failures of a project (or one workload) split into episodes, the
changes around the start of each ranked as leads, the access to the failing workloads.

| Parameter | Default | |
|---|---|---|
| `project` | required | the project where it fails |
| `workload` | all | a Cloud Run service or job, a Composer environment, a principal |
| `since` | `24h` | how far back to look for failures |
| `lookback` | `1h` | how far before the start of an episode to look for changes |
| `at` | latest | the episode at this time (ISO 8601, UTC), compared to the second: a time copied from an answer picks its episode |
| `related_projects` | none | also read the changes of these projects: shared secrets or databases; the Shared VPC host is found and read on its own (`shared_vpc_host`) |

Returns `episodes` (each with `top_lead`), `leads` and a `timeline` for the detailed episode,
`lead_rule`, `access`, `changes_read_in`, `not_checked` and `start_uncertain`. `metrics` gives,
for the failing Cloud Run services, `before` and `after` the start (requests per minute, 5xx, p95
latency, instances), `errors_start` per the metrics and the steps closest to the start.

An MCP App: the clients that render MCP Apps also show the incident page in the conversation
(`ui://orbee/incident.html`). The page travels in the result's `_meta`, kept out of the model's
context, and only to clients that advertise MCP Apps support.

## list_failures

| Parameter | Default | |
|---|---|---|
| `projects` | every project under the organization | project IDs |
| `since` | `24h` | window ending now |
| `service` | all | `cloud_run`, `bigquery`, `composer` |
| `kind` | all | `request` (5xx), `container`, `application`, `job_execution`, `job`, `task`... |
| `workload` | all | workloads containing this text |
| `max_groups` | `50` | most recent failure groups returned |
| `detail` | `false` | full messages (tracebacks) instead of first lines |
| `limit` | `500` | maximum error entries read per project |

Returns a `summary` per project, product and kind first, then the groups. A `request` group
carries `requests`, the exact 5xx count from Cloud Monitoring, beside `entries`, the log entries
read; `server_errors` lists the counts per service and status, with their source, window and the
projects whose metrics could not be read.

## list_changes

| Parameter | Default | |
|---|---|---|
| `since` | `24h` | window length |
| `until` | now | end of the window: a failure's `first_seen` gives what changed just before it |
| `projects` | the organization and its projects | project IDs |
| `method`, `resource`, `actor` | all | texts to contain, any case, applied before the limit |
| `limit` | `100` | maximum number of changes returned |
| `source` | configured | `logging` or `bigquery` |

## list_access

| Parameter | Default | |
|---|---|---|
| `member`, `role`, `resource` | all | texts to contain, any case |
| `risky_only` | `false` | only bindings with a risk |
| `limit` | `5000` | maximum number of bindings returned |

Direct bindings only: group members and bindings inherited from a parent are not expanded. An
empty answer for a member is not proof that they have no access: use `check_access`.

## check_access

| Parameter | Default | |
|---|---|---|
| `principal` | required | `user:`, `group:`, `serviceAccount:`, or a bare email |
| `resource` | required | `projects/<id>`, `folders/<n>`, `organizations/<n>` or a full resource name |
| `permissions` | any role | only these permissions |

Policy Analyzer, groups and parents expanded. Returns `verdict` (`granted`, `conditional`,
`no_path_found`, `unknown`), `answer` (one sentence to repeat as is), the `paths` (role,
`granted_on`, `inherited`, `via_groups`, condition, `evidence_url`), `gaps` (what could not be read)
and `not_checked`. Each call spends one of 20 Policy Analyzer queries per organization per day.

## bigquery_costs

| Parameter | Default | |
|---|---|---|
| `since` | `30d` | look-back window, up to 180 days |
| `top` | `10` | projects, principals and jobs returned |
| `regions` | dataset locations, plus `eu` and `us` | regions to read |

Returns `total`, `projects`, `principals` and `jobs` (bytes billed, `estimated_usd`, `slot_hours`,
the job's `console_url`), the `regions` read, `region_errors`, `price_note` and `not_checked`.
`estimated_usd` is an on-demand list price estimate, never the bill.

## find_waste

| Parameter | Default | |
|---|---|---|
| `max_calls` | `90` | Recommender calls at most |
| `unattended` | `true` | include the unattended projects (one call) |
| `top` | `50` | recommendations returned, largest saving first |

Returns `recommendations` (kind, project, resource, priority, `monthly_saving`, `console_url`),
`monthly_savings`, `by_kind`, `by_project`, `evaluated`, `not_read`, `over_budget`, `saving_note`
and `not_checked`. A recommendation without a saving has no estimate, not a zero cost.

## coverage

`since` (default `7d`), `source`. Which projects Orbee sees, and its blind spots.

## doctor

`projects`, `source`. Which permissions the caller misses, and the commands that grant them.
