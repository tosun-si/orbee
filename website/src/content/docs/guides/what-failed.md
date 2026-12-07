---
title: What failed
description: orbee failures — Cloud Run, BigQuery and Composer errors, and VPC Service Controls denials, across every project, grouped per error.
---

```bash
orbee failures --since 12h                                  # every active project under ORBEE_PARENT
orbee failures -p billing-dev -p billing-prd --since 24h
orbee failures --since 7d --service cloud_run --kind request  # 5xx only
orbee failures --since 7d --service bigquery                # failed or refused jobs
orbee failures --since 7d --service vpc_sc                  # requests a perimeter refused
orbee failures -p billing-prd -o json                       # with a Logs Explorer link to each failure
```

Failures are read at the source, in Cloud Logging, at severity `ERROR` and above:

| Product | Kinds |
|---|---|
| Cloud Run services | `request` (5xx, grouped per status), `container` (crash, memory limit, startup probe), `application` (grouped per error line) |
| Cloud Run jobs | `job_execution` (grouped per execution) |
| BigQuery | `job`: failed while running or refused when submitted, grouped per error and principal |
| Cloud Composer | `task` (per task run and try), `dag_import` (broken DAGs), `component` (scheduler, triggerer) |
| VPC Service Controls | `denied`: a request a service perimeter refused, grouped per perimeter, reason, call and principal |

`--service` and `--workload` narrow at the source, before the limit: a busy product or service
cannot push the others out. `--kind` narrows what was read.

## VPC Service Controls denials

A request refused by a service perimeter is written to the Policy Denied audit log of the
project, at `ERROR`, whether or not audit logs are configured: no setup, the same Logging read
permission. Each denial gives the perimeter, the reason Google states (`NO_MATCHING_ACCESS_LEVEL`,
`RESOURCES_NOT_IN_SAME_SERVICE_PERIMETER`...), the call (service and method), the resource, the
caller IP and the principal, which is the workload of the failure:

```bash
orbee failures --service vpc_sc --workload etl@     # what this service account was refused
```

Dry-run violations are left out: they refuse nothing. In `orbee incident`, a change of a perimeter
or an access level (Access Context Manager, logged in the organization) is a possible lead.

## Reading many projects

Access is checked first (`testIamPermissions`), then projects are read in batches of 20, four
batches at a time. When one noisy service fills `--limit`, its project keeps its most recent
entries and is reported as truncated, and the others are read again without it: one noisy service
cannot hide the others. A read refused by the Cloud Logging quota is retried with a growing wait
before its projects are reported unreachable.

A project Orbee cannot read is listed as unreachable, its failures unknown, and the command exits
with `3`. When no project can be read, it fails with `1`.

## Exact 5xx counts

Log entries are read newest first, up to `--limit`: on a noisy service, the entries read are a floor.
Orbee also counts every 5xx a Cloud Run service answered from its `run.googleapis.com/request_count`
metric in Cloud Monitoring, over the same window, in parallel with the logs:

```
5xx requests counted by Cloud Monitoring (Cloud Run request_count, request_latencies, container/instance_count)
┏━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━┓
┃ Where                ┃ Status ┃ Requests ┃ Log entries read ┃
┡━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━┩
│ billing-prd          │ 503    │ 18,532   │ 500 (cut)        │
│ checkout             │        │          │                  │
└──────────────────────┴────────┴──────────┴──────────────────┘
```

In JSON, each `request` group carries `requests` (exact) beside `entries` (read), and
`server_errors` gives the counts with their own source and window. Metrics are kept six weeks: a
longer window is counted from there, and `server_errors.since` says so. A project without
`monitoring.timeSeries.list` is listed as not counted, unknown rather than zero; the logs still
answer.
