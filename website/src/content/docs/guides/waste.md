---
title: What runs for nothing
description: orbee waste — Google's recommendations to remove idle resources, shrink oversized ones and reclaim unattended projects, across the organization.
---

```bash
orbee waste
orbee waste --top 50 -o json
orbee waste --no-unattended --max-calls 200
```

Orbee reads Google's open recommendations from the Recommender API, in place: no export, no setup
beyond the API in `ORBEE_PROJECT`. It returns the recommendations, the largest saving first, with
totals per kind and per project. They are to check, never applied: Orbee is read-only.

## What it reads

| Kind | Recommendations |
|---|---|
| idle | VMs, disks, IP addresses, images, Cloud SQL instances nobody uses |
| oversized | VM and instance group machine types, Cloud SQL tiers bigger than their use |
| cost | Cloud Run services whose CPU allocation costs more than needed |
| unattended | projects with almost no use, or no active owner: reclaim or delete them |

Not read: commitments (CUD), BigQuery partitioning, GKE, reservations and bucket soft delete.

## How it reads them

The Recommender API answers one project, location and recommender at a time, and accepts
neither a wildcard location nor, except for unattended projects, an organization. Orbee asks Cloud
Asset Inventory which projects and locations hold a VM, a disk, an address, an image, an instance
group, a Cloud SQL instance or a Cloud Run service, and calls only there, at most `--max-calls`
times (90 by default: the read quota is 100 a minute on an organization without paid support).
Unattended projects take one call on the organization.

| Field | Means |
|---|---|
| `evaluated` | calls answered: nothing proposed there means the recommender looked and found nothing |
| `not_read` | calls denied or failed, with the permission to grant: their recommendations are missing |
| `over_budget` | calls left out by `--max-calls`: raise it to read them |

A resource younger than its recommender's observation period (about two weeks for a VM) has no
recommendation yet. The command exits with `3` when a call was not read.

## What the saving means

`monthly_saving` is Google's estimate (`costProjection`) at list price, before negotiated prices
and discounts, ramped to 30 days and summed per currency, never converted. Most recommendations
carry none: an unattended project is a security and cleanup matter. No estimate is not a zero
cost. A bigger machine type proposed for a busy VM is a cost rise, not a saving.

## Permissions

The ten `recommender.*Recommendations.list` permissions on the organization or folder (in the
Orbee Reader role, or `roles/recommender.viewer`), `cloudasset.assets.searchAllResources`, and the
Recommender API on in `ORBEE_PROJECT`, the quota project: not in the projects read. Basic roles
such as Viewer miss some of them (the Cloud Run cost recommendations): the call is then reported in
`not_read`, never as nothing to clean up.
