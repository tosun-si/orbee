---
name: orbee-update-clients
description: Update Orbee in every local client after a release — the orbee CLI (uv tool), the Claude Code plugin, the Antigravity plugin (shared by the Antigravity CLI and App) and the Claude Desktop MCP servers pinned to orbee@<version> — keeping ORBEE_PROJECT and ORBEE_PARENT. Trigger when asked to update or upgrade Orbee everywhere / in all clients / locally, right after an Orbee release is published on PyPI, or when a client still runs an older Orbee.
---

# Update Orbee in every local client

One script does the work, the same way every time (macOS, best-effort), from the repo root:

```bash
scripts/update-clients.sh          # latest version on PyPI
scripts/update-clients.sh 0.7.0    # a given version
```

It updates, in order, and skips a client that is not installed:

| Client | How |
|---|---|
| CLI | `uv tool install orbee==X`, retried until the PyPI index has it |
| Claude Code | `claude plugin marketplace update orbee` + `claude plugin update orbee@orbee` |
| Antigravity CLI and App | `agy plugin install https://github.com/tosun-si/orbee` (no `update` command); the plugin's variables are kept, a `NAME=value` paste is fixed to `value`, the plugin is re-enabled |
| Claude Desktop | every MCP server whose args pin `orbee@<version>` is moved to the new version; a server on a git branch of the repo (`uvx --from git+…@branch`) is moved back to `orbee@<version>`; a local checkout (`uv run --directory`) is reported and left as is |

## Run it

1. Right after a release, wait for the `release.yml` run of the tag to be green first: the Claude
   Code and Antigravity plugins are served from `main` and pin `uvx orbee@X`, which must be on PyPI.
2. Run the script, then report per client the version now installed, from its output.
3. Tell the user to restart what is open: Claude Code (`/reload-plugins` or a new session),
   Claude Desktop (Cmd+Q, then relaunch), the Antigravity App.

## When something fails

- `uv tool install` keeps retrying: the version is not on PyPI yet or does not exist; check
  `https://pypi.org/project/orbee/X/`.
- Antigravity shows the plugin disabled or without settings: `agy plugin enable orbee`, then check
  `plugins.orbee.mcp.orbee_orbee.variables` in `~/.gemini/config/config.json`.
- Claude Desktop server reported "not pinned to a release" (a local checkout): it is deliberate
  dev work; mention it, never edit it without asking.
- Not on macOS, or the script fails on a client: use the per-client commands of
  `website/src/content/docs/start/installation.md#upgrade`.
- Never print or copy the settings' values into an issue, a PR or any public place: they name the
  user's organization.
