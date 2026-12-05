---
title: Installation
description: Install the Orbee CLI, point it at your organization, check its permissions.
---

## Install

Orbee is a Python package on PyPI. With [uv](https://docs.astral.sh/uv/):

```bash
uv tool install orbee          # or: pipx install orbee
orbee --version
```

`uvx orbee <command>` runs it without installing.

## Configure

Orbee uses your Application Default Credentials and two settings:

```bash
gcloud auth application-default login

export ORBEE_PROJECT=my-platform-tools          # the project Orbee's API calls are billed to
export ORBEE_PARENT=organizations/123456789012  # or folders/456, or the organization number
```

`ORBEE_PROJECT` needs the Cloud Logging and Cloud Asset APIs enabled. Every setting is listed in
[Configuration](../../reference/configuration/).

## Check

```bash
orbee doctor
```

`doctor` tests every permission Orbee needs with `testIamPermissions` and prints the commands an
administrator runs to grant what is missing. See [Permissions](../permissions/).

## First questions

```bash
orbee coverage --since 7d                         # which projects Orbee sees
orbee failures --since 24h                        # what failed
orbee incident -p my-project --workload checkout  # what happened to a service
```

To ask them from an agent instead, install the [Claude Code plugin](../../agents/claude-code-plugin/) or the [Antigravity plugin](../../agents/antigravity-plugin/).
