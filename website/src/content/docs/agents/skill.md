---
title: The orbee skill
description: An Agent Skill that teaches any agent to answer with Orbee the right way.
---

The [`skills/orbee`](https://github.com/tosun-si/orbee/tree/main/skills/orbee) folder is an
[Agent Skill](https://agentskills.io). The Claude Code and Antigravity plugins ship it; any agent that reads
Agent Skills can use it with the [MCP server](../mcp-server/).

It teaches the agent to:

- **pick the tool by the question**: `investigate_incident` for "what happened to this service",
  `list_failures` then `investigate_incident` for "what failed", `coverage` before "nothing
  failed";
- **narrow before widening**: filter at the source, read the `summary` first, ask for the hour
  before a failure with `until` rather than a week of the organization;
- **read every episode** of an incident before saying that no change preceded the failures;
- **keep the strength of a lead** as the tool gives it, and never call a lead the cause;
- **keep the answer contract** in every reply: source, window, collection time, blind spots,
  evidence links.

It holds an example: the calls for a real question, and an answer that keeps the contract.

## Install it alone

Copy `skills/orbee` into the skills folder of your agent (`.claude/skills/` for Claude Code), or
distribute it with [pollen](https://github.com/groupbees/pollen) from the `tosun-si/orbee`
repository.
