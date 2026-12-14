---
title: Who has access
description: orbee access — every IAM binding of the organization in one search, with its risks.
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
above it. Effective access is planned for a later release.
Who granted a binding, and when: `orbee changes --method SetIamPolicy`. The command exits with `3`
when the bindings are cut at `--limit`.
