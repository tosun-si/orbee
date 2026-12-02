---
title: What happened to a service
description: orbee incident — failures split into episodes, the changes before each ranked as leads, on one timeline.
---

```bash
orbee incident -p my-project --workload checkout --since 7d
orbee incident -p my-project --workload checkout --since 7d --at 2026-11-27T22:30
orbee incident -p my-project --since 3d --related net-host-project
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
| **possible** | changes it earlier, changes another workload of the project just before (a dependency), or changes access, a secret, the network, a database or an API |
| **excluded** | after the first failure: it cannot have started it (it may be the fix, or a rollback) |
| unlikely | any other change of the project before the first failure |

A lead is a hypothesis to check, never a cause. Each one links to its audit log entry, and the
failures link to theirs.

## Where changes are read

Besides the project, Orbee reads the changes of the folders and organization above it (an
organization IAM binding, a policy) and of the projects passed with `--related`: a Shared VPC host,
a project of shared secrets or databases. A change there is possible when it is cross-cutting,
unlikely otherwise. The answer lists where it read, and what it did not check: other projects,
and metrics.

## When the start is uncertain

A noisy service can fill the read limit, and the real start of the episode falls outside it. The
answer then says `start_uncertain`, and reads the changes from the start of the window instead of
the visible start. Narrow `--since` or `--workload` to find the real start.

## Exit code

`3` when failures or changes were cut, or a source could not be read: the answer is partial.
