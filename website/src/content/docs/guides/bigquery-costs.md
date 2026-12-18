---
title: What BigQuery costs
description: orbee bigquery-costs — the projects, principals and query jobs that bill the most, across the organization.
---

```bash
orbee bigquery-costs --since 30d
orbee bigquery-costs --since 7d --top 20 --region eu --region europe-west1
orbee bigquery-costs -o json
```

Orbee reads `INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION`, one query per region, in `ORBEE_PROJECT`:
no export, no setup, 180 days of history. It returns the total, then the projects, principals and
jobs that billed the most, costliest first.

## What the figures mean

| Figure | Means |
|---|---|
| Billed | bytes billed by on-demand queries, in binary units like BigQuery bills them |
| ~USD | the bytes billed at the on-demand list price ($6.25/TiB): an estimate, never the bill |
| Slot-h | slot-hours: what a reservation pays for, where bytes billed are not the cost |

The estimate ignores the free tier, discounts and regional prices. A script's own job is left
out: its child jobs carry the bytes, and counting both would bill them twice.

## Regions

`JOBS_BY_ORGANIZATION` is regional. Without `--region`, Orbee reads the locations of the
organization's datasets (Cloud Asset Inventory) plus the US and EU multi-regions, where a query on
a public dataset runs. A job in another region, without any dataset of the organization, is not
seen: name it with `--region`. A region that cannot be read is named, and the command exits with `3`.

## What it never reads

The query text and the results: each job links to its page in the console, where whoever may
read it opens it. Storage, streaming inserts, BI Engine and reservation commitments are not
query jobs and are not counted.

## Permissions

`bigquery.jobs.listAll` on the organization (in the Orbee Reader role, or
`roles/bigquery.resourceViewer`) and `bigquery.jobs.create` on `ORBEE_PROJECT`
(`roles/bigquery.jobUser`). With a folder as `ORBEE_PARENT`, the permission is still needed on the
organization, and only the jobs of the folder's projects are counted.
