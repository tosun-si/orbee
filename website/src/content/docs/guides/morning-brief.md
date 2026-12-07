---
title: Morning brief
description: orbee brief — what failed, what changed and the sensitive changes since yesterday, per team.
---

```bash
orbee brief                                  # last 24 h, the whole organization
orbee brief --owners owners.toml             # per team, and what no team owns
orbee brief --team payments --since 3d -o json
```

One answer to "anything I should know this morning?": for each team, its failures (most entries
first), its changes counted per project and actor, and its **sensitive** changes.

## Sensitive changes

A change is sensitive when it touches access or the perimeter: IAM policies, service account
keys, custom roles, organization policies, firewall rules, project deletion, VPC Service Controls
perimeters and access levels. They are grouped per
actor, method and resource, people before service accounts: a Terraform apply that rewrites the
same policy twenty times, logged under two method names, is one line with its count. Each group
links to its latest audit entry.

## Teams

Without an ownership file, the brief has one section for the organization. With one, each team
gets its own, and what no team owns comes last as `unassigned`: nothing is dropped. Changes on the
folders and the organization itself belong to no project, so they land in `unassigned` too.

```toml
[teams.payments]
projects = ["billing-prd", "billing-dev"]   # owned whole
workloads = ["shared-prd/checkout"]         # project/workload, in a shared project

[teams.data]
projects = ["lake-prd"]
```

Point `ORBEE_OWNERS` at the file, or pass `--owners`. With `--team`, only that team's projects are
read: faster, and the answer names the team. Teams with nothing to report are listed as quiet.

## Reading it

Failures and changes are read in parallel, across every project under `ORBEE_PARENT`: expect
20 to 60 seconds for an organization of about a hundred projects. The answer carries both
sources, the window and the collection time; an unreadable project is listed, its failures
unknown, and failures or changes cut at a limit make it partial (exit code `3`). Each team also
gets the exact 5xx count of its Cloud Run services, from Cloud Monitoring.

From the brief, go deeper with [`orbee incident`](../incidents/) on a failing workload.
