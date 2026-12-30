# Roadmap

Orbee grows by the questions it can answer reliably, not by the number of GCP services it
touches. A capability ships when its answer carries scope, freshness, evidence and its blind
spots. Release notes: [GitHub Releases](https://github.com/tosun-si/orbee/releases).

## Released

### v0.1.0: what changed, what failed, who has access

- [x] `orbee changes`: changes across projects from the Admin Activity audit logs in Cloud Logging
      (no setup, 400 days), filtered by window, project, method, resource and actor, with evidence links
- [x] Long windows over a whole organization read in time slices, 5 projects per call, within the
      Logging read quota; noise (Apigee status reports, Cloud SQL connects) left out
- [x] `--source bigquery`: the same changes from an aggregated sink (`org-setup` module, export off by default)
- [x] `orbee failures`: Cloud Run (5xx, container failures, application errors, job executions),
      failed BigQuery jobs, Cloud Composer (Airflow) tasks, DAG imports and components; noisy
      projects cut and reported, access checked with testIamPermissions
- [x] `orbee coverage`: projects under the parent, last change, readable logs; blind spots flagged
- [x] `orbee access`: every direct IAM binding under the parent (searchAllIamPolicies), filtered by
      member, role and resource, with its risks (public, basic role to a person, external)
- [x] `orbee doctor` and the Orbee Reader custom role: four read permissions on the parent, kept in
      sync with the code
- [x] `orbee incident`: failures split into episodes, the changes around each start ranked as leads
      by a stated rule, the access to the failing workloads
- [x] MCP server (`orbee mcp`, stdio) with answers sized for an agent: summaries, filters, compact fields
- [x] Published on PyPI with Trusted Publishing

### v0.2.0: incidents beyond the project, for AI agents

- [x] Changes outside the project in `orbee incident`: the folders and organization above it, the
      related projects named by the caller (Shared VPC host, shared secrets)
- [x] The best lead of every episode, changes read per episode on busy projects
- [x] Claude Code plugin (marketplace in this repo) and the `orbee` Agent Skill
- [x] Documentation site: [tosun-si.github.io/orbee](https://tosun-si.github.io/orbee/)

### v0.3.0: a reliable incident start, the morning brief

- [x] Incident start found on noisy projects: failures read further back until a quiet period, the
      start bounded by the window's first failure when it stays cut
- [x] `orbee brief` / `morning_brief`: failures, changes and sensitive changes since yesterday, per team
- [x] Ownership file: teams ↔ projects ↔ workloads (TOML), what no team owns reported as unassigned

### v0.4.0: exact 5xx, metrics around an incident

- [x] 5xx counts from Cloud Monitoring (request_count) beside the log entries read, exact even
      when a service is noisy, in `orbee failures` and `orbee brief`
- [x] Metrics around an incident start: requests, 5xx, p95 latency and instances of the failing Cloud
      Run services, before and after, and when the 5xx began per the metrics

### v0.5.0: the incident as a page

- [x] `orbee incident -o html`: a self-contained page with the incident timeline (requests, 5xx,
      p95 latency and instances per step, the failures logged shaded, the leads as markers), the
      leads with their evidence, the failures, the access and what was not checked; no script, no LLM
- [x] One set of credentials for every client, its token fetched once (0.4.2)
- [x] Antigravity plugin (MCP server and the `orbee` skill); the skill renders an incident as its
      page when asked (0.5.1)

### v0.6.0: requests refused by a perimeter

- [x] VPC Service Controls denials as failures (`vpc_sc`, `denied`) in `orbee failures`,
      `orbee incident` and `orbee brief`: the perimeter, the reason, the call, the resource, the
      caller and the principal, from the Policy Denied audit log; dry run left out
- [x] Perimeter and access level changes (Access Context Manager) as possible leads and sensitive
      changes
- [x] `--service` narrows the failures at the source: a busy product no longer hides another

### v0.7.0: the incident page in the agent's conversation

- [x] `investigate_incident` as an MCP App: the incident page (timeline, leads, failures, access)
      shown in the conversation by the clients that render MCP Apps (Antigravity App, Claude
      Desktop and claude.ai, VS Code with GitHub Copilot, Goose), the same plain-text answer for
      the others (Claude Code, the Antigravity CLI and IDE)
- [x] The page rendered by Orbee as today, handed to a `ui://` template that only displays it: no
      chart logic in the browser, the same page as `orbee incident -o html`

### v0.8.0: who can reach what, through groups and parents

- [x] Inherited bindings and nested groups expanded (Policy Analyzer): "can X access Y", through
      which group or parent (`orbee can`, `check_access`)

### v0.9.0: where else to look

- [x] Related projects of an incident found without being named: the Shared VPC host from Compute
      Engine (`shared_vpc_host`), its changes read with the project's

### v0.10.0: what BigQuery costs, and who

- [x] The most expensive BigQuery projects, principals and queries from
      `INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION` (bytes billed, slots), no setup (`orbee bigquery-costs`,
      `bigquery_costs`)
- [x] An incident time copied from an answer picks its episode, `--at` takes the times Orbee
      prints, and the incident payload says when its metric points are cut (0.10.1)

### v0.11.0: what runs for nothing

- [x] Idle and oversized resources across the organization from the Recommender API (VMs, disks,
      IP addresses, images, instance groups, Cloud SQL, the Cloud Run CPU allocation) and the
      unattended projects, with Google's estimated saving per currency; asked only where Cloud
      Asset Inventory finds a resource, within a call budget; recommendations to check, never
      applied (`orbee waste`, `find_waste`)

## Next

### v0.12: what costs more since a change

- [ ] A cost rise per project and service tied to the changes before it, from the Cloud Billing
      export to BigQuery when the organization has one
- [ ] Commitments (CUD) and BigQuery partitioning recommendations, with the billing permissions they need
- [ ] Carbon footprint per project from the Carbon Footprint export, when present

### Backlog

- [ ] The perimeters a project belongs to, their ingress and egress rules (Access Context Manager)
- [ ] The incident page in the Antigravity side panel, the header and the timeline in the
      conversation
- [ ] Failures of more services: GKE (crash loops, OOM kills, nodes), Cloud SQL (errors,
      failovers, storage full), Pub/Sub (push errors, dead letters), load balancer 5xx, Cloud
      Scheduler, Workflows and Cloud Build runs
- [ ] The network of a service: VPC, subnet, Shared VPC host, peering, NAT, Private Service
      Connect, the firewall rules that apply, and the network changes as incident leads
- [ ] Public exposure: buckets and Cloud Run services open to `allUsers`, external IPs, Cloud
      SQL with a public IP
- [ ] Deadlines: certificates expiring, secrets never rotated, old service account keys, runtimes
      and GKE versions at end of life, quotas close to their limit
- [ ] Dataflow job failures
- [ ] Brief delivered to a Slack webhook (scheduled Cloud Run job)
- [ ] Projects mode without parent: projects listed in a config file, coverage on that list
- [ ] Existing sink mode: read an audit dataset or log bucket the organization already exports to
- [ ] Change noise filter configurable (methods left out are fixed in `orbee.core.changes.NOT_CHANGES` today)
- [ ] Cloud Asset Inventory export of IAM policies to BigQuery, with daily snapshots and diffs
- [ ] `orbee-web`: a local chat over Orbee's tools (ADK agent, AG-UI, CopilotKit components for the
      timeline, the brief and the access), model on Vertex AI through ADC; a separate package that
      depends on the published `orbee`, localhost and single user

Declared bindings only: IAM conditions are shown, not evaluated; deny policies and principal
access boundaries are out of scope until stated otherwise.

## Later, driven by real requests

Terraform drift, Security Command Center findings, org policy exceptions.

## Out of scope

Storing metrics, logs or traces, dashboards, per-application alerting: Cloud Monitoring,
Grafana and Datadog do that. Writes to the platform.
