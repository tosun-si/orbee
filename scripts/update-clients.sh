#!/usr/bin/env bash
# Update Orbee in every local client: the CLI, Claude Code, Antigravity (CLI and App), Claude Desktop.
#
#   scripts/update-clients.sh          # the latest version on PyPI
#   scripts/update-clients.sh 0.7.0    # a given version
#
# macOS. A client that is not installed is skipped. Settings (ORBEE_PROJECT, ORBEE_PARENT) are kept.
# The Antigravity and Claude Desktop configuration formats are not documented: if this script fails
# on them, use the commands of https://tosun-si.github.io/orbee/start/installation/#upgrade
set -euo pipefail

VERSION="${1:-$(curl -fsS https://pypi.org/pypi/orbee/json | python3 -c 'import json,sys; print(json.load(sys.stdin)["info"]["version"])')}"
DESKTOP_CONFIG="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
AGY_CONFIG="$HOME/.gemini/config/config.json"

step() { printf '\n\033[1m%s\033[0m\n' "$1"; }
skip() { printf '  skipped: %s\n' "$1"; }

echo "Orbee $VERSION"

step "CLI (uv tool)"
until uv tool install -q --force --refresh-package orbee "orbee==$VERSION"; do
  echo "  not on the index yet, retrying in 10 s"; sleep 10
done
orbee --version | sed 's/^/  /'

step "Claude Code (plugin)"
if command -v claude >/dev/null; then
  claude plugin marketplace update orbee
  claude plugin update orbee@orbee
else
  skip "claude not found"
fi

step "Antigravity CLI and App (plugin, shared by both)"
if command -v agy >/dev/null; then
  # A reinstall can drop the plugin's settings or leave it disabled: keep them and re-enable it.
  saved="$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["plugins"].get("orbee", {})))' "$AGY_CONFIG" 2>/dev/null || echo '{}')"
  agy plugin install https://github.com/tosun-si/orbee
  python3 - "$AGY_CONFIG" "$saved" <<'EOF'
import json, sys
path, saved = sys.argv[1], json.loads(sys.argv[2])
config = json.load(open(path))
plugin = config.setdefault("plugins", {}).setdefault("orbee", {})
for server, settings in saved.get("mcp", {}).items():
    variables = plugin.setdefault("mcp", {}).setdefault(server, {}).setdefault("variables", {})
    for name, value in settings.get("variables", {}).items():
        if not variables.get(name):
            variables[name] = value
for settings in plugin.get("mcp", {}).values():
    variables = settings.get("variables", {})
    for name, value in variables.items():
        if isinstance(value, str) and value.startswith(f"{name}="):  # pasted as NAME=value
            variables[name] = value.removeprefix(f"{name}=")
plugin["enabled"] = True
json.dump(config, open(path, "w"), indent=2)
for settings in plugin.get("mcp", {}).values():
    for name, value in settings.get("variables", {}).items():
        print(f"  {name}={value}")
EOF
  agy plugin list --json | python3 -c '
import json, sys
plugin = next(p for p in json.load(sys.stdin) if p["name"] == "orbee")
print("  orbee", plugin["version"], "enabled" if plugin["enabled"] else "DISABLED")'
else
  skip "agy not found"
fi

step "Claude Desktop (MCP servers pinned to orbee@<version>)"
if [[ -f "$DESKTOP_CONFIG" ]]; then
  python3 - "$DESKTOP_CONFIG" "$VERSION" <<'EOF'
import json, re, sys
path, version = sys.argv[1], sys.argv[2]
config = json.load(open(path))
changed = False
for name, server in config.get("mcpServers", {}).items():
    args = server.get("args", [])
    if "--from" in args and re.search(r"git\+https://github\.com/tosun-si/orbee", " ".join(args)):
        # A branch under test (`uvx --from git+...@branch orbee mcp`): back to the release, as `uvx orbee@X mcp`.
        print(f"  {name}: {' '.join(args)} -> orbee@{version} mcp")
        server["args"] = args = [f"orbee@{version}", "mcp"]
        changed = True
        continue
    pinned = [i for i, arg in enumerate(args) if re.fullmatch(r"orbee@[\w.]+", arg)]
    for i in pinned:
        if args[i] != f"orbee@{version}":
            print(f"  {name}: {args[i]} -> orbee@{version}")
            args[i], changed = f"orbee@{version}", True
        else:
            print(f"  {name}: already orbee@{version}")
    if not pinned and any("orbee" in arg for arg in args):
        print(f"  {name}: not pinned to a release ({' '.join(args)}), left as is")
if changed:
    json.dump(config, open(path, "w"), indent=2)
    print("  restart Claude Desktop (Cmd+Q) to load it")
EOF
else
  skip "no Claude Desktop config"
fi

step "Done: restart Claude Desktop and the Antigravity App if they are open."
