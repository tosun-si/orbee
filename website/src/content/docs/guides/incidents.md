---
title: What happened to a service
description: orbee incident — failures split into episodes, the changes before each ranked as leads, on one timeline.
---

```bash
orbee incident -p my-project --workload checkout --since 7d
orbee incident -p my-project --workload checkout --since 7d --at 2026-11-27T22:30
orbee incident -p my-project --since 3d --related shared-secrets-project
orbee incident -p my-project --workload checkout -o html > incident.html   # the timeline, as a page
```

One call answers "what happened to checkout?": what failed, what changed just before, who can
reach the service.

## Episodes

The failures of the project, or of one workload, are split into **episodes**: more than 30 minutes
without an error starts a new one. A service that failed on Monday and again on Thursday has two
episodes, each with its own explanation. Every episode carries its best lead; the latest one (or
the one at `--at`) is detailed with a timeline.

## Leads

Every change around the start of an episode becomes a **lead**, one per resource, ranked by a rule
anyone can check:

| Strength | Rule |
|---|---|
| **strong** | changes the failing workload, at most 15 minutes before the first failure |
| **possible** | changes it earlier, changes another workload of the project just before (a dependency), or changes access, a secret, the network, a database, an API or a VPC Service Controls perimeter |
| **excluded** | after the first failure: it cannot have started it (it may be the fix, or a rollback) |
| unlikely | any other change of the project before the first failure |

A lead is a hypothesis to check, never a cause. Each one links to its audit log entry, and the
failures link to theirs.

## Where changes are read

Besides the project, Orbee reads the changes of the folders and organization above it (an
organization IAM binding, a policy), of its Shared VPC host and of the projects passed with
`--related`: a project of shared secrets or databases. The Shared VPC host is found on its own,
from Compute Engine (`projects.getXpnHost`, permission `compute.projects.get`): a firewall rule, a
route or a subnet changed there breaks the service projects without showing in their logs. A
change there is possible when it is cross-cutting, unlikely otherwise. The answer lists where it
read (`changes_read_in`, `shared_vpc_host`), and what it did not check: other projects, CPU and
memory. When the host cannot be read, the answer says why instead of reading less in silence.

## Metrics around the start

For the Cloud Run services failing in the episode (the three with the most errors), Orbee reads
their metrics in Cloud Monitoring from `--lookback` before the start to `--lookback` after, one-minute
steps, in parallel with the changes:

```
Metrics  checkout (Cloud Monitoring (...), 1 min steps, 2026-11-27 21:30:00 → 2026-11-27 23:30:00 UTC)
  before the start  118.4 req/min · 0 5xx · p95 92 ms · 3 instances max
  after the start   96.7 req/min · 4,210 5xx · p95 3,120 ms · 12 instances max
  5xx started 2026-11-27 22:24:00 UTC per the metrics, 6 min before the first failure logged
```

- **before / after**: requests per minute, 5xx, the worst p95 latency and the most instances, on
  each side of the first failure logged;
- **5xx started**: when the 5xx began per the metrics. It is earlier than the first failure logged
  when the logs were cut, or when the first errors were not logged at `ERROR`. On an uncertain
  start, the metrics are read from the window's first failure, coarser steps beyond six hours, and
  `failing_from_first_step` says the 5xx began before the steps read.

Metrics are context, like access: a service whose metrics cannot be read is reported under
`not_checked`, and the rest of the answer stands. They need `monitoring.timeSeries.list`, part of
the [Orbee Reader role](../../start/permissions/).

## As a page

`-o html` writes one self-contained page: no script, nothing loaded, ready to attach to a
postmortem or a ticket. For each Cloud Run service with metrics, a timeline draws the requests and
5xx per step, the p95 latency and the instances, with the failures logged shaded and every strong,
possible and excluded lead as a marker at its time. Below: the leads with their evidence links, the
failure groups, who can reach the workload, the other episodes and what was not checked. Without
metrics, the timeline shows the failures and the leads only.

The page carries the same answer as the JSON: its sources, windows and collection time, and a
**partial** badge with the reasons when the answer is.

### In the agent's conversation

The `investigate_incident` MCP tool is an [MCP App](https://modelcontextprotocol.io/extensions/apps/overview):
in the clients that render MCP Apps (Antigravity App, Claude Desktop and claude.ai, VS Code with GitHub Copilot, Goose), the same page appears in the conversation, in the
client's light or dark theme, with a full-screen button when the client has one. Orbee renders it;
the view only displays it, and opens the evidence links through the client. The page goes to the
view, not to the model: the agent reads the same JSON answer as in any other client. Claude Code
and the Antigravity CLI and IDE show no MCP App: there, `orbee incident -o html` gives the page.

## When the start is uncertain

Failures are read newest first, so a noisy outage fills the read limit with its last hours. Orbee
then reads further back, up to four more times, until a quiet period of 30 minutes shows before
the episode: its start is then known, even on a busy project.

When the outage is longer than that, the answer says `start_uncertain` (on the answer and on the
oldest episode), and reads the changes from the start of the window instead of the visible start.
One more read, oldest first, bounds the start: `start_between` the first failure of the window and
the visible start. When that first failure is at the very start of the window
(`failing_at_window_start`), the outage may be older than the window: widen `--since`. Otherwise,
narrow `--since` or `--workload` to find the real start.

## Exit code

`3` when failures or changes were cut, or a source could not be read: the answer is partial.
