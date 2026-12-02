---
title: What changed
description: orbee changes — every deployment, IAM binding and configuration change, 400 days back, filtered at the source.
---

```bash
orbee changes --since 24h
orbee changes --since 7d -p billing-prd
orbee changes --since 200d -p billing-dev --method UpdateProject   # who renamed this project?
orbee changes --since 7d --actor alice@ --resource checkout
orbee changes --since 2h -o json                                   # with a console link to each entry
```

Orbee reads the Admin Activity audit logs of the organization, its folders and its projects, where
Google keeps them for 400 days. Nothing to export or set up.

## Filters

`--method`, `--resource` and `--actor` match any part, in any case, and apply at the source,
before `--limit`. `-p` names projects; without it, every project under `ORBEE_PARENT` and the
parent itself are read.

## Noise left out

Some Admin Activity entries change nothing: Apigee status heartbeats, Cloud SQL connections,
operation polls. On a real organization they are most of the log and would push the changes out
of the limit, so they are left out; the answer's source says which.

## Long windows

Cloud Logging scans every entry of the window, so Orbee reads 5 projects per call and long windows
in time slices, 32 reads at a time, within the read quota (200 requests per minute per user). A
rare method over 200 days across 84 projects takes about 25 seconds; one project, a few. For
months of history with SQL, use the [BigQuery source](../../reference/bigquery-source/).
