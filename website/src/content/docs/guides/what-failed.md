---
title: What failed
description: orbee failures — Cloud Run, BigQuery and Composer errors across every project, grouped per error.
---

```bash
orbee failures --since 12h                                  # every active project under ORBEE_PARENT
orbee failures -p billing-dev -p billing-prd --since 24h
orbee failures --since 7d --service cloud_run --kind request  # 5xx only
orbee failures --since 7d --service bigquery                # failed or refused jobs
orbee failures -p billing-prd -o json                       # with a Logs Explorer link to each failure
```

Failures are read at the source, in Cloud Logging, at severity `ERROR` and above:

| Product | Kinds |
|---|---|
| Cloud Run services | `request` (5xx, grouped per status), `container` (crash, memory limit, startup probe), `application` (grouped per error line) |
| Cloud Run jobs | `job_execution` (grouped per execution) |
| BigQuery | `job`: failed while running or refused when submitted, grouped per error and principal |
| Cloud Composer | `task` (per task run and try), `dag_import` (broken DAGs), `component` (scheduler, triggerer) |

`--service`, `--kind` and `--workload` narrow at the source, before the limit.

## Reading many projects

Access is checked first (`testIamPermissions`), then projects are read in batches. When one noisy
service fills `--limit`, its project keeps its most recent entries and is reported as truncated,
and the others are read again without it: one noisy service cannot hide the others.

A project Orbee cannot read is listed as unreachable, its failures unknown, and the command exits
with `3`. When no project can be read, it fails with `1`.
