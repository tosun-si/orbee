---
name: orbee
description: How to answer questions about a Google Cloud organization with the Orbee MCP tools (morning_brief, investigate_incident, list_failures, list_changes, list_access, check_access, bigquery_costs, find_waste, coverage, doctor) — what changed, what failed, who has access, what happened to a service, what BigQuery costs, what runs for nothing — with evidence and without claiming causes. Use when the Orbee MCP server is connected and the user asks about incidents, errors, 5xx, failed jobs, deployments, IAM changes, public or external access, BigQuery costs, or blind spots across GCP projects.
license: Apache-2.0
compatibility: Needs the Orbee MCP server (`uvx orbee mcp`, PyPI package orbee) with ORBEE_PROJECT and ORBEE_PARENT set, and the Orbee Reader role on the organization.
---

# Using Orbee

Orbee reads a Google Cloud organization at the source: Admin Activity audit logs (changes), workload
logs (Cloud Run, BigQuery, Composer failures, VPC Service Controls denials), IAM policies (access). It is read-only. Every answer
carries its source, window and blind spots: your job is to keep them in what you tell the user.

## Pick the tool by the question

| The user asks | Start with |
|---|---|
| "Anything I should know this morning?", "what happened overnight?" | `morning_brief` (`team` for one team) |
| "What happened to <service>?", "why did <service> fail?" | `investigate_incident` (project + workload), one call |
| "What failed this week?", "any errors?" | `list_failures`, then `investigate_incident` per failing workload |
| "Why was this call refused?", "blocked by VPC SC?", "PERMISSION_DENIED by organization's policy" | `list_failures` with `service: vpc_sc` (and `workload`: the principal), then `list_changes` with `method: accesscontextmanager` |
| "What changed?", "who changed <thing>?", "who granted <role>?" | `list_changes` with `method`, `resource` or `actor` |
| "Who has access to <thing>?", "anything public or external?" | `list_access` (`risky_only` for risks) |
| "Can <person> access <thing>?", "why does X have access?", "through which group?" | `check_access`, once per question |
| "What does BigQuery cost?", "which project / who / which query costs the most?" | `bigquery_costs` |
| "What do we pay for nothing?", "idle VMs?", "unused projects?", "where can we save?" | `find_waste`, once |
| "Can I trust this?", "is this everything?" | `coverage` |
| A tool says a source is unreachable or a permission is missing | `doctor`, and relay its grant commands |
| "Show it as a page / timeline / chart", "something to attach to the postmortem" | the `orbee` CLI: `orbee incident ... -o html` (see below) |

Prefer `investigate_incident` to `list_failures` + `list_changes` whenever a failing workload is
known: it splits the failures into episodes and ranks the changes around each start in one call.

## Narrow before you widen

- Filter at the source: `service`, `kind` (`request` for 5xx, `job` for BigQuery, `denied` for
  VPC SC), `workload` on `list_failures`; `method`, `resource`, `actor` on `list_changes`; `member`, `role`, `resource` on
  `list_access`. Raising `limit` or `max_groups` is the last resort.
- Read `summary` first (`list_failures`, `list_changes`): it counts everything, then zoom in.
- For "what changed before this failure", call `list_changes` with `until` = the failure's
  `first_seen` and `since` = `1h`, on its project — never a week of the whole organization.
- A long window over every project takes up to a minute: name the projects when you know them.

## Read an incident answer

- `episodes`: failures more than 30 minutes apart are separate incidents. Read **every**
  `episodes[].top_lead` before saying that no change preceded the failures — the latest episode is
  often a small aftershock of an earlier one. Call again with `at` to detail another episode.
- `leads` follow `lead_rule`. Report each lead with **the strength the tool gave**:
  - `strong`: a change of the failing workload at most 15 minutes before the first failure;
  - `possible`: earlier, another workload of the project just before (a dependency), or a
    cross-cutting change (IAM, secret, network, database, API), inside or outside the project;
  - `excluded`: after the first failure; it may be the fix or the rollback, not the cause.
  Never upgrade a `possible` lead to strong, never call any lead "the cause".
- `start_uncertain: true`: Orbee read further back and still found no quiet period before the
  episode: it may have started earlier; give `start_between`, and narrow `since` or `workload` to find
  the real start. `failing_at_window_start: true`: it may predate the window; say so, widen `since`.
- `changes_read_in` and `not_checked`: when no strong lead is found, say where Orbee looked and
  what it did not check, and suggest `related_projects` (a project of shared secrets or databases)
  when the failure looks like a dependency. The Shared VPC host is found and read on its own:
  `shared_vpc_host` names it; never ask for it in `related_projects`.
- `access`: who can reach the failing workload; `allUsers` means customers saw the errors.
- `metrics`: compare `before` and `after` (traffic, 5xx, p95, instances). An `errors_start` earlier
  than `first_failure` is the better start: read the changes before it (`at`, `lookback`).

## Show an incident as a page

Clients that render MCP Apps (Antigravity App, Claude Desktop and claude.ai, VS Code with
GitHub Copilot) already show the incident page under the `investigate_incident` answer: point the
user to it, do not render it again. Elsewhere (Claude Code, the Antigravity CLI and IDE), or when
the user wants a file, and you can run shell commands, render it with the CLI, which uses the
same settings and credentials as the server:

```bash
orbee incident -p <project> --workload <svc> --since 7d --at <episode start, ISO 8601 UTC> -o html > <svc>-incident.html
open <svc>-incident.html   # xdg-open on Linux
```

- One command, read-only; `--at` takes the episode's time with seconds. Pick `project`, `workload`
  and `at` from an `investigate_incident` answer when you have one, else from the user's question.
- The page is self-contained (no script, nothing loaded): requests and 5xx per step, p95 latency
  and instances, the failures shaded, every strong, possible and excluded lead as a marker, then
  the leads with their evidence, the failures, the access and what was not checked.
- Then summarize it in a few lines, with the contract below. If `orbee` is not on the `PATH`,
  `uvx orbee incident ...` runs it; without a shell, say the page needs the CLI and answer from
  `investigate_incident`.

## The answer contract, in every reply

- State the source, the projects, the window (UTC) and the collection time.
- `unreachable` projects and coverage blind spots are **unknown**, never healthy. `complete:
  false`, `truncated`, `start_uncertain`: say what may be missing.
- Count 5xx with `requests` (Cloud Monitoring, exact), not `entries` (log entries read, a floor
  when the project is truncated). A project in `server_errors.unreachable` was not counted.
- A change close to a failure is a **lead to check**, with the evidence link of both: write
  "started 18 s after `UpdateService` on keycloak by <actor> — a strong lead", not "caused by".
- Give the `evidence_url` of every fact you rely on, so a person can check it in the console.
- Access findings name real people and exposures: report them plainly, do not speculate about
  intent.
- `list_access` returns direct bindings only: group members and inherited bindings are not
  expanded. Never answer "X has no access to Y" from an empty result: call `check_access`.
- `check_access` spends one of 20 Policy Analyzer queries per organization per day: once per
  question, never in a loop over projects or principals. Repeat its `answer`; `unknown` is never
  "no access", and `no_path_found` still leaves deny policies unchecked: give `not_checked`.
- `bigquery_costs`: `estimated_usd` is an on-demand list price estimate, never the bill: say so
  with `price_note`; a job on a reservation costs slot-hours, not bytes. Name the `regions` read
  and any `region_errors`. Link the jobs by `console_url`: the query text is not returned.
- `find_waste`: `monthly_saving` is Google's estimate at list price: say so with `saving_note`; a
  recommendation without one has no estimate, never a zero cost. Recommendations are to check, never
  applied: link each by `console_url`. Name `not_read` and `over_budget`: those recommendations are
  missing, so never answer "nothing to clean up" from a partial answer.

## Example: "Did a change break our public services this week?"

Call, in this order:

```text
list_access(member="allUsers", role="run.invoker")            # which services are public
list_failures(since="7d", service="cloud_run", kind="request") # which of them had 5xx
investigate_incident(project="<p>", workload="<svc>", since="7d")  # per failing service
investigate_incident(project="<p>", workload="<svc>", since="7d", at="<episode start>")  # an older episode
```

Write the answer like this:

```text
Window 2026-11-24 23:12 → 2026-12-01 23:13 UTC, collected 23:13 UTC, 84 projects, none unreadable.
- keycloak (solis-dev, public): 162 × 503 from 11-27 22:20:52. Strong lead: UpdateService keycloak
  by ci@solis-dev, 18 s before the first 503 [change] [503]. A hypothesis to check, not a proven cause.
- api (billing-prd, public): 7 000 × 500, ongoing. No lead in the project, its folders or the
  organization or its Shared VPC host; not checked: other projects (shared secrets?), metrics.
```

## When a tool fails

A tool error names the missing permission or the unreadable source. Relay it as is, then call
`doctor` for the grant commands. An error is an answer ("I cannot see X"), not an empty result.
