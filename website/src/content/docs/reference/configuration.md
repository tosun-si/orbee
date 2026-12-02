---
title: Configuration
description: The environment variables Orbee reads.
---

| Variable | Default | |
|---|---|---|
| `ORBEE_PROJECT` | required | the project Orbee's API calls are billed to; with the BigQuery source, it hosts the dataset |
| `ORBEE_PARENT` | none | the organization or folder covered: `organizations/123`, `folders/456`, or the organization number. Needed without `-p` |
| `ORBEE_INTERNAL_DOMAINS` | the organization's domain | comma-separated domains of the organization, for `orbee access`: members of other domains are external |
| `ORBEE_OWNERS` | none | TOML file of teams, their projects and workloads, for `orbee brief` per team |
| `ORBEE_AUDIT_SOURCE` | `logging` | where `changes` and `coverage` read the audit logs: `logging` or `bigquery` |
| `ORBEE_AUDIT_DATASET` | `orbee_audit` | the dataset of the BigQuery source |
| `ORBEE_MAX_BYTES_BILLED` | 5 GiB | the scan limit of one BigQuery query: above it, the query fails instead of costing |

Credentials are the Application Default Credentials (`gcloud auth application-default login`,
or the service account of the machine).

`ORBEE_PROJECT` needs the Cloud Logging and Cloud Asset APIs enabled: Cloud Asset Inventory checks
its quota on it.
