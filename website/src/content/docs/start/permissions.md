---
title: Permissions
description: The read permissions Orbee needs, the Orbee Reader role, and how to grant it.
---

Every permission Orbee needs is a read. The list is the contract, short enough for a security team
to review:

| Permission | Lets Orbee |
|---|---|
| `resourcemanager.projects.get` | list the projects under the parent |
| `resourcemanager.folders.get` | list the folders, read the folders above a project |
| `logging.logEntries.list` | read audit and workload logs |
| `monitoring.timeSeries.list` | count the 5xx of the Cloud Run services, exact where the logs are cut |
| `cloudasset.assets.searchAllIamPolicies` | list the IAM bindings of everything under the parent |
| `cloudasset.assets.analyzeIamPolicy`, `cloudasset.assets.searchAllResources` | answer "can X reach Y" through groups and parents, with Policy Analyzer (`orbee can`) |
| `compute.projects.get` | find the Shared VPC host of a project in incident, to read its changes too |
| `bigquery.jobs.listAll` | read the query jobs of the organization, never their results (`orbee bigquery-costs`) |
| 10 `recommender.*Recommendations.list` | read Google's recommendations to remove idle resources, shrink oversized ones and reclaim unattended projects, never act on them (`orbee waste`) |

Granted on the organization or a folder, they are inherited by every project below it.
`orbee bigquery-costs` also needs `bigquery.jobs.create` on `ORBEE_PROJECT`, where its queries
run (`roles/bigquery.jobUser`, granted by the `org-setup` module); `orbee waste` needs the
Recommender API on there (`recommender.googleapis.com`), not in the projects read. Reading
every project's logs is the sensitive part: grant it on a folder, or project by project, when the
whole organization is too wide.

## The Orbee Reader role

These permissions make one custom role, **Orbee Reader**. Two ways to create and grant it:

- `orbee doctor --member group:platform-team@example.com` prints the `gcloud` commands;
- the [`org-setup`](https://github.com/tosun-si/orbee/tree/main/terraform/modules/org-setup)
  Terraform module creates it and grants it in one apply:

```hcl
module "orbee" {
  source = "git::https://github.com/tosun-si/orbee.git//terraform/modules/org-setup?ref=v0.11.0"

  project_id     = "my-platform-tools"
  parent_type    = "organization"
  parent_id      = "123456789012"
  reader_members = ["group:platform-team@example.com"]
}
```

Prefer predefined roles? `parent_reader_access = "predefined_roles"` grants `roles/browser`,
`roles/logging.viewer`, `roles/monitoring.viewer`, `roles/cloudasset.viewer`,
`roles/compute.networkViewer`, `roles/bigquery.resourceViewer` and `roles/recommender.viewer` instead.

Without `monitoring.timeSeries.list` on a project, Orbee still answers from its logs and says that
the project's 5xx were not counted.

Granting is the one step that writes, done once by an administrator. Orbee itself never grants
anything.
