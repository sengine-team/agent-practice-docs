#!/bin/sh
set -eu
curl -fsSLo /tmp/install-uv.sh https://astral.sh/uv/install.sh
sh /tmp/install-uv.sh
export PATH="$HOME/.local/bin:$PATH"
export UV_PYTHON=3.13
uv python install 3.13
uv build --wheel --out-dir /tmp/wheels
sh ./install.sh client --wheel-dir /tmp/wheels --host none
agent-practice-docs --help
sh ./scripts/install-writing-docs.sh --help
