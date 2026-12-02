# Roadmap

Orbee grows by the questions it can answer reliably, not by the number of GCP services it
touches. A capability ships when its answer carries scope, freshness, evidence and its blind
spots.

## v0.1: what changed

- [x] `org-setup` Terraform module: aggregated sink of Admin Activity audit logs to BigQuery
- [x] `orbee changes`: changes across projects, filtered by window and project, with evidence links
- [x] Cloud Logging audit source by default (no setup, 400 days), BigQuery sink as `--source bigquery`
- [x] `orbee coverage`: projects under the parent, last change, readable logs; blind spots flagged
- [x] `orbee failures`: Cloud Composer (Airflow) task, DAG import and component errors, read at the source
- [x] `orbee failures` on Cloud Run: 5xx requests, container failures, application errors, job executions
- [x] Batched Cloud Logging reads (50 projects per call), noisy projects cut and reported, access checked with testIamPermissions
- [ ] 5xx counts from Cloud Monitoring (request_count) rather than counted log entries, exact even when a service is noisy
- [ ] Dataflow job failures
- [x] Orbee Reader custom role: three read permissions on the parent, kept in sync with the code
- [ ] Projects mode without parent: projects listed in a config file, coverage on that list
- [ ] Existing sink mode: read an audit dataset or log bucket the organization already exports to
- [ ] Change noise filter configurable (methods left out are fixed in `orbee.core.changes.NOT_CHANGES` today)
- [x] MCP server (`orbee mcp`, stdio) exposing the same use cases to Claude Code, Gemini CLI and other MCP clients
- [ ] Release to PyPI

## v0.2: morning brief

- [ ] `orbee brief`: failures, changes and sensitive IAM changes since yesterday, per team
- [ ] Ownership file: team ↔ projects ↔ services, so questions use team names
- [ ] Delivery to a Slack webhook (scheduled Cloud Run job)

## v0.3: access

- [x] `orbee access`: every direct IAM binding under the parent (searchAllIamPolicies), filtered by
      member, role and resource, with its risks (public, basic role to a person, external)
- [ ] Inherited bindings and nested groups expanded (Policy Analyzer, Cloud Identity): "can X
      access Y", through which group or parent
- [ ] Cloud Asset Inventory export of IAM policies to BigQuery, with daily snapshots and diffs
- [x] `orbee doctor`: the permissions Orbee misses per source, and the commands that grant them

Declared bindings only: IAM conditions are shown, not evaluated; deny policies and principal
access boundaries are out of scope until stated otherwise.

## v0.4: incidents

- [x] `orbee incident` / `investigate_incident`: failures split into episodes, the changes around
      each start ranked as leads by a stated rule, the access to the failing workloads
- [x] Changes outside the project: the folders and organization above it, related projects named by
      the caller (Shared VPC host, shared secrets)
- [ ] Related projects found without being named (Shared VPC host from Compute, needs a permission)
- [ ] Metrics around the start (request count, latency, instances) from Cloud Monitoring

## Later, driven by real requests

Cost changes explained by platform changes, quotas, Terraform drift, Security Command Center
findings.

## Out of scope

Storing metrics, logs or traces, dashboards, per-application alerting: Cloud Monitoring,
Grafana and Datadog do that. Writes to the platform.
