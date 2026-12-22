#!/usr/bin/env bash
# Accept "sh install.sh" from dash and ash. macOS ships a compatible Bash.
if [ -z "${BASH_VERSION:-}" ]; then
	exec bash "$0" "$@"
fi
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "$ROOT/install.sh" writing-docs "$@"
