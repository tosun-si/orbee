---
title: Who has access
description: orbee access lists every IAM binding of the organization with its risks; orbee can tells whether one principal reaches one resource, through groups and parents.
---

```bash
orbee access --risky                            # public, owner/editor to a person, external members
orbee access --member alice@                    # everything alice holds, on any resource
orbee access --role roles/owner -o json         # every owner, with a link to the IAM page
orbee access --resource billing --role storage
```

One Cloud Asset Inventory search covers the organization (or folder), its folders, projects and
the resources with a policy of their own: buckets, datasets, secrets, service accounts. A few
seconds for thousands of bindings.

## Risks

| Risk | Means |
|---|---|
| `public` | granted to `allUsers` or `allAuthenticatedUsers` |
| `basic_role` | owner or editor granted to a person or a group |
| `external` | a user, group or domain outside the organization's domain, or `ORBEE_INTERNAL_DOMAINS` |

When the organization's domain cannot be read and `ORBEE_INTERNAL_DOMAINS` is not set, external
members are not assessed, and the answer says so.

## Limits

Bindings are direct: access through a group's members or inherited from a parent is not expanded.
An empty answer for a member is therefore not proof that they have no access: they may reach the
resource through a group they belong to, or through a binding on a folder or the organization
above it. Ask `orbee can` for that (below).
Who granted a binding, and when: `orbee changes --method SetIamPolicy`. The command exits with `3`
when the bindings are cut at `--limit`.

## Can this person reach this resource

```bash
orbee can alice@example.com projects/billing-prd
orbee can group:data@example.com //storage.googleapis.com/projects/_/buckets/exports -P storage.objects.get
orbee can ci@tools.iam.gserviceaccount.com folders/123456789 -o json
```

Policy Analyzer expands the nested groups and the folders and organization above the resource,
under `ORBEE_PARENT`. Each path names the role, where it is granted (`inherited` when on a
parent), the groups from the binding down to the principal, and the IAM condition with whether
Policy Analyzer could decide it.

| Verdict | Means | Exit |
|---|---|---|
| `granted` | a path without condition, or with a condition evaluated true | `0` |
| `conditional` | paths exist, each behind a condition that depends on the request | `3` |
| `unknown` | no path found, but groups or policies could not be read: proves nothing | `3` |
| `no_path_found` | the analysis saw everything and found no path through allow policies | `4` |

Not checked, and said with every answer: IAM deny policies and principal access boundaries,
conditions that depend on the request, access gained by impersonating a service account.

### Quota and permissions

Policy Analyzer allows **20 queries per organization per day** without Security Command Center
Premium or Enterprise at the organization level, shared by every Policy Analyzer tool. One
`orbee can` is one query; when the quota is used up, Orbee says so and concludes nothing.

It needs `cloudasset.assets.analyzeIamPolicy`, `cloudasset.assets.searchAllResources` and
`cloudasset.assets.searchAllIamPolicies` on the parent (the Orbee Reader role, or
`roles/cloudasset.viewer`), `iam.roles.get` when custom roles are involved, and `groups.read` in
Google Workspace or Cloud Identity to expand the groups.
