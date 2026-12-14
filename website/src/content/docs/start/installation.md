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

## Upgrade

Each client keeps its own copy of Orbee: update the ones you use. Releases are listed on
[GitHub](https://github.com/tosun-si/orbee/releases).

| Client | Command |
|---|---|
| CLI | `uv tool upgrade orbee` (or `pipx upgrade orbee`) |
| Claude Code plugin | `claude plugin marketplace update orbee && claude plugin update orbee@orbee`, then a new session |
| Antigravity plugin, CLI and App | `agy plugin install https://github.com/tosun-si/orbee` (it replaces the installed one), then check in the plugin settings that it is enabled and `ORBEE_PROJECT` and `ORBEE_PARENT` are still set |
| Claude Desktop, or any client configured by hand | set the new version in its args, `["orbee@X.Y.Z", "mcp"]`, then restart the client |

A server started as `uvx orbee mcp`, without a version, keeps the version `uvx` cached first:
`uvx orbee@latest mcp` checks for a newer one at each start.

On macOS, [`scripts/update-clients.sh`](https://github.com/tosun-si/orbee/blob/main/scripts/update-clients.sh)
does all of it in one run: `scripts/update-clients.sh` for the latest version, or
`scripts/update-clients.sh X.Y.Z`. It skips the clients you do not have, keeps the Antigravity
plugin's settings and re-enables it, and moves the Claude Desktop servers pinned to `orbee@<version>`.
It edits the Antigravity and Claude Desktop configuration files, whose format these clients do not
document: if a client changes it, use the commands above.
