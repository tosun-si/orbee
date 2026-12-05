#!/usr/bin/env bash
# The plugins run `uvx orbee@X.Y.Z`: their versions and pins (Claude Code: .claude-plugin/plugin.json;
# Antigravity: .antigravity-plugin/plugin.json and mcp_config.json) must match the package version
# (and the tag on a release), or installs from main break.
set -euo pipefail

package="$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"
plugin="$(jq -r '.version' .claude-plugin/plugin.json)"
pin="$(jq -r '.mcpServers.orbee.args[0]' .claude-plugin/plugin.json)"
ag_plugin="$(jq -r '.version' .antigravity-plugin/plugin.json)"
ag_pin="$(jq -r '.mcpServers.orbee.args[0]' mcp_config.json)"

status=0
[ "${plugin}" = "${package}" ] || { echo "::error file=.claude-plugin/plugin.json::version ${plugin} != pyproject.toml ${package}"; status=1; }
[ "${pin}" = "orbee@${package}" ] || { echo "::error file=.claude-plugin/plugin.json::pin ${pin} != orbee@${package}"; status=1; }
[ "${ag_plugin}" = "${package}" ] || { echo "::error file=.antigravity-plugin/plugin.json::version ${ag_plugin} != pyproject.toml ${package}"; status=1; }
[ "${ag_pin}" = "orbee@${package}" ] || { echo "::error file=mcp_config.json::pin ${ag_pin} != orbee@${package}"; status=1; }
if [ -n "${1:-}" ]; then
  [ "${1}" = "v${package}" ] || { echo "::error::tag ${1} != version ${package}"; status=1; }
fi
[ "${status}" -eq 0 ] && echo "pyproject.toml, both plugins and their uvx pins agree on ${package}${1:+ (tag ${1})}"
exit "${status}"
