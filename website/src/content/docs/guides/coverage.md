---
title: Where Orbee is blind
description: orbee coverage and orbee doctor — which projects Orbee sees, which permissions it misses.
---

## Coverage

```bash
orbee coverage --since 7d
```

Lists every active project under `ORBEE_PARENT`, nested folders included, with the time of its
last change in the window and whether its logs can be read. A project seen in the audit logs but
not listed (a folder you cannot browse), or whose logs cannot be read, is a **blind spot**: the
command exits with `3`. A project without change in the window is quiet, not blind.

Run it before concluding that nothing failed or changed across the organization.

## Doctor

```bash
orbee doctor --member group:platform-team@example.com
orbee doctor -p billing-dev -p billing-prd     # projects named one by one, without a parent
```

Checks every permission each source needs with `testIamPermissions`, and prints the commands an
administrator runs to grant what is missing. A check that cannot run is reported as unknown, with
its reason, never as passed. Exits with `3` when a permission is missing or could not be checked.
