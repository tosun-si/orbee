---
title: Claude Code plugin
description: Install Orbee in Claude Code in one line — the MCP server and the skill that teaches the agent to use it.
---

```
/plugin install orbee --marketplace tosun-si/orbee
```

The plugin bundles:

- the **Orbee MCP server**, started with `uvx orbee mcp`;
- the **orbee skill**, which teaches the agent to pick the right tool, narrow before widening,
  read every episode of an incident and keep the [answer contract](../../reference/answer-contract/).

When the plugin is enabled, Claude Code asks for two values:

| Value | Setting |
|---|---|
| GCP project for Orbee's API calls | `ORBEE_PROJECT` |
| Organization or folder to cover | `ORBEE_PARENT` |

Change them later with `claude plugin configure orbee`, or from the command line:

```bash
claude plugin install orbee@orbee --config project=my-platform-tools --config parent=123456789012
```

## Requirements

- [uv](https://docs.astral.sh/uv/) on the `PATH`: the server runs through `uvx`;
- Application Default Credentials (`gcloud auth application-default login`);
- the [Orbee Reader role](../../start/permissions/) on the organization or folder.

## Try it

Start a new session and ask, for example:

> Which public Cloud Run services had 5xx errors this week, and did a change come before them?

The agent loads the skill, then calls `list_access`, `list_failures` and `investigate_incident`.
`/mcp` shows the server and its tools.
