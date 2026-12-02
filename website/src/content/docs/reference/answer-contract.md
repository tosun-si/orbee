---
title: The answer contract
description: What every Orbee answer states, and how unknowns, cuts and correlations are reported.
---

Every answer of Orbee, from the CLI or the MCP server, keeps the same contract. It is what lets a
person or an agent trust an answer, and know when not to.

## Every answer states

- **its source**: which Google Cloud API, and what was left out (for example the audit entries that
  change nothing);
- **its scope**: the projects read, or the organization or folder they were discovered under;
- **its window**: since and until, in UTC;
- **its collection time**.

## Unknown is not healthy

- A project whose logs cannot be read is listed in `unreachable`, with the reason. Its failures or
  changes are unknown, not absent.
- When no project can be read, the command fails (exit code `1`) instead of answering "nothing".
- A source that cannot be read is an error, never an empty answer.

## Cut answers say so

- `truncated`, `truncated_projects`, `complete: false`, `start_uncertain`: facts may be missing,
  and the answer says which.
- The CLI exits with `3` for a partial answer, so a script never reads it as all clear.

## Correlation is not causation

A change close in time to a failure is a **lead**, ranked by a stated rule (see
[incidents](../../guides/incidents/)), with the evidence of both. Orbee never says "caused by".

## Evidence

Every fact carries an `evidence_url`: the Logs Explorer entry of a change or a failure, the IAM
page of a binding. A person can check any claim in the Google Cloud console.
