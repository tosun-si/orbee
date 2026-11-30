# Orbee

**Understand your Google Cloud platform. Across projects. With context.**

Orbee answers the questions a platform team asks every morning and during every incident,
across all the projects of an organization at once:

- What changed since yesterday, and who changed it?
- What failed last night on this team's projects?
- Which changes came right before this incident?
- Who has access to this resource, and through which group or inherited binding?

Orbee is **read-only**. It does not store your metrics or logs: it exports the audit trail and
the inventory it needs to one BigQuery dataset, queries the sources for the details, and links
every answer to its evidence in the Google Cloud console.

> Status: pre-alpha. `orbee changes`, `orbee failures` (Cloud Run, Cloud Composer), `orbee coverage` and
> the MCP server work end to end; see [the roadmap](docs/roadmap.md).

## How it works

```
organization / folder
 ├── project A ┐
 ├── project B ├─ aggregated log sink ──▶ BigQuery dataset (one table, partitioned) ──▶ orbee CLI / MCP
 └── project C ┘   (Admin Activity audit logs)
```

The [`org-setup`](terraform/modules/org-setup) Terraform module creates the sink, the dataset
and the read permissions in one apply. A cross-project question is then one partition-pruned
query, bounded by `ORBEE_MAX_BYTES_BILLED`.

## Quick start

```hcl
module "orbee" {
  source = "git::https://github.com/tosun-si/orbee.git//terraform/modules/org-setup?ref=main"

  project_id     = "my-platform-tools"
  parent_type    = "organization"
  parent_id      = "123456789012"
  reader_members = ["group:platform-team@example.com"]
}
```

Applying it needs `roles/logging.configWriter` and the right to grant roles on the organization
(or folder), and the rights to create a dataset and grant roles in `project_id`. The sink creates
its table with the first exported entry.

The module also grants `reader_members` two read-only roles on the organization (or folder),
inherited by every project: `roles/browser` to list the projects and `roles/logging.viewer` to
read the workload logs. Set `parent_reader_roles = []` to grant them project by project instead.

```bash
uv tool install git+https://github.com/tosun-si/orbee.git
gcloud auth application-default login

export ORBEE_PROJECT=my-platform-tools      # terraform output project_id
export ORBEE_AUDIT_DATASET=orbee_audit      # terraform output dataset_id
export ORBEE_PARENT=organizations/123456789012  # terraform output parent

orbee changes --since 24h
orbee changes --since 7d -p solis-prd -p billing-prd
orbee changes --since 2h -o json            # with a console link to each log entry
```

### What failed: Cloud Run and Cloud Composer

```bash
orbee failures --since 12h                        # every active project under ORBEE_PARENT
orbee failures -p solis-dev -p solis-prd --since 24h
orbee failures -p solis-prd -o json               # with a Logs Explorer link to each failure
```

Failures are read at the source, in Cloud Logging, project by project: nothing is copied. Orbee
keeps the `ERROR` entries of:

- **Cloud Run services**: 5xx requests grouped per status, container failures (crash, memory
  limit, startup probe) and application errors grouped per error line;
- **Cloud Run jobs**: errors grouped per execution;
- **Cloud Composer**: Airflow task errors grouped per task run (every attempt), broken DAGs and
  scheduler or triggerer errors.

Access is checked first (testIamPermissions), then projects are read in batches of 50 per Cloud
Logging call: an 84-project organization answers in about 30 seconds over 7 days. When one
noisy service fills `--limit`, its project keeps the most recent entries and is reported as
truncated, and the others are read again without it.

A project Orbee cannot read is listed as unreachable, its failures unknown, and the command
exits with code `3`; when no project can be read, it fails with code `1`.

### Coverage: where Orbee is blind

```bash
orbee coverage --since 7d
```

Lists every active project under `ORBEE_PARENT`, nested folders included, with the time of its
last change in the window and whether its logs can be read. A project seen in the audit logs but
not listed (a folder you cannot browse), or whose logs cannot be read, is a blind spot: the
command exits with code `3`. A project without change in the window is quiet, not blind.

Every answer states its source, its scope, the time window and when it was collected. A source
Orbee cannot read is an error, never an empty answer.

## MCP server

`orbee mcp` serves the same questions as read-only MCP tools over stdio: `list_changes`,
`list_failures` and `coverage`. They return the same payloads as `-o json`, and the server instructions tell
the agent to keep the answer contract: state source, scope, window and collection time, treat
unreachable projects as unknown, and present a change near a failure as a hypothesis.

```bash
# Claude Code
claude mcp add orbee -e ORBEE_PROJECT=my-platform-tools -e ORBEE_AUDIT_DATASET=orbee_audit \
  -e ORBEE_PARENT=organizations/123456789012 -- orbee mcp
```

```json
// Gemini CLI: ~/.gemini/settings.json
{
  "mcpServers": {
    "orbee": {
      "command": "orbee",
      "args": ["mcp"],
      "env": {
        "ORBEE_PROJECT": "my-platform-tools",
        "ORBEE_AUDIT_DATASET": "orbee_audit",
        "ORBEE_PARENT": "organizations/123456789012"
      }
    }
  }
}
```

The server uses your Application Default Credentials, and reads its settings on the first tool
call: a missing setting comes back as a tool error naming the variable.

## Principles

- **Read-only.** No write to your platform.
- **Unknown is not healthy.** What Orbee cannot see is reported as such.
- **Observed, not guessed.** A change close to an incident is a lead to check, not a cause.
- **Evidence.** Every fact links back to its source.
- **Bounded cost.** Every query has a time window and a scan limit.

## Development

```bash
cp .envrc.example .envrc && direnv allow
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

## License

[Apache 2.0](LICENSE)
