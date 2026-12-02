#!/usr/bin/env bash
# The plugin runs `uvx orbee@X.Y.Z`: its version and pin must match the package version
# (and the tag on a release), or installs from the marketplace break.
set -euo pipefail

package="$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"
plugin="$(jq -r '.version' .claude-plugin/plugin.json)"
pin="$(jq -r '.mcpServers.orbee.args[0]' .claude-plugin/plugin.json)"

status=0
[ "${plugin}" = "${package}" ] || { echo "::error file=.claude-plugin/plugin.json::version ${plugin} != pyproject.toml ${package}"; status=1; }
[ "${pin}" = "orbee@${package}" ] || { echo "::error file=.claude-plugin/plugin.json::pin ${pin} != orbee@${package}"; status=1; }
if [ -n "${1:-}" ]; then
  [ "${1}" = "v${package}" ] || { echo "::error::tag ${1} != version ${package}"; status=1; }
fi
[ "${status}" -eq 0 ] && echo "pyproject.toml, plugin.json and its uvx pin agree on ${package}${1:+ (tag ${1})}"
exit "${status}"
