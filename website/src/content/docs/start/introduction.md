---
title: Introduction
description: What Orbee is, the questions it answers, and the principles behind its answers.
---

Orbee answers the questions a platform team asks every morning and during every incident, across
all the projects of a Google Cloud organization at once:

- What happened to this service, and did a change come right before?
- What failed last night, on which projects?
- What changed since yesterday, and who changed it?
- Who has access to this resource, and is anything public or open to another domain?
- Where is Orbee blind?

It is a CLI and an MCP server. People run the commands; AI agents call the same questions as
tools.

## How it reads

Orbee reads what Google already keeps, at the source:

| Question | Source |
|---|---|
| What changed | Admin Activity audit logs, in Cloud Logging (kept 400 days by Google) |
| What failed | Cloud Run, BigQuery and Composer logs, VPC Service Controls denials, in Cloud Logging |
| Who has access | IAM policies, in Cloud Asset Inventory |
| Which projects | Resource Manager |

Nothing is copied, nothing is installed in your organization. An optional
[BigQuery source](../../reference/bigquery-source/) keeps the audit logs longer than 400 days.

## Principles

- **Read-only.** Four read permissions, nothing else: Orbee never writes to your platform.
- **Unknown is not healthy.** A project Orbee cannot read is reported as unreachable, never as quiet.
- **Observed, not guessed.** A change close to a failure is a lead to check, never a cause.
- **Evidence.** Every fact links to its entry in the Google Cloud console.
- **Bounded.** Every read has a window and a limit, and says when it was cut.

These rules are the [answer contract](../../reference/answer-contract/).
