---
title: MCP server
description: Use Orbee from any MCP client — Claude Code, Antigravity and others — over stdio.
---

`orbee mcp` serves the questions as read-only MCP tools over stdio. They return the same payloads
as `-o json`, sized for an agent's context, and the server instructions tell the agent to keep the
answer contract.

## Claude Code, without the plugin

```bash
claude mcp add orbee -s user -e ORBEE_PROJECT=my-platform-tools \
  -e ORBEE_PARENT=organizations/123456789012 -- uvx orbee mcp
```

## Antigravity, without the plugin

```bash
agy mcp add orbee -e ORBEE_PROJECT=my-platform-tools \
  -e ORBEE_PARENT=organizations/123456789012 uvx orbee mcp
```

Gemini CLI reads the same `mcpServers` block from `~/.gemini/settings.json`; Google now points
individual users to Antigravity CLI.

## Any other client

Run `uvx orbee mcp` as a stdio server with `ORBEE_PROJECT` and `ORBEE_PARENT` in its environment.
The server reads its settings on the first tool call: a missing setting comes back as a tool
error naming the variable.

`investigate_incident` is an MCP App: Antigravity App, Claude Desktop and claude.ai, VS Code with GitHub Copilot, Goose show the incident page in
the conversation; the other clients get the same answer without it.

The tools are listed in [MCP tools](../../reference/mcp-tools/). With an agent that reads
[Agent Skills](https://agentskills.io), add the [orbee skill](../skill/).
