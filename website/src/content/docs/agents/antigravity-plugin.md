---
title: Antigravity plugin
description: Install Orbee in Google Antigravity (CLI and IDE) — the MCP server and the skill that teaches the agent to use it.
---

```bash
agy plugin install https://github.com/tosun-si/orbee
```

The plugin works in Antigravity CLI (`agy`) and in the Antigravity IDE, which share installed
plugins. It bundles:

- the **Orbee MCP server**, started with `uvx orbee mcp`;
- the **orbee skill**, which teaches the agent to pick the right tool, narrow before widening,
  read every episode of an incident and keep the [answer contract](../../reference/answer-contract/).

## Configure it

The plugin installs **disabled** until its two values are set:

| Value | Setting |
|---|---|
| GCP project for Orbee's API calls | `ORBEE_PROJECT` |
| Organization or folder to cover | `ORBEE_PARENT` |

In `agy`, open `/plugin`, select `orbee` in the Installed tab and press Space: a dialog asks for
each value. In the IDE, turn it on from Customizations > Installed.

## Requirements

- [uv](https://docs.astral.sh/uv/) on the `PATH`: the server runs through `uvx`;
- Application Default Credentials (`gcloud auth application-default login`);
- the [Orbee Reader role](../../start/permissions/) on the organization or folder.

## Try it

Start a new session and ask, for example:

> Which public Cloud Run services had 5xx errors this week, and did a change come before them?

The agent loads the skill, then calls `list_access`, `list_failures` and `investigate_incident`.
`agy plugin list` shows the plugin, its skill and its MCP server.
