#!/usr/bin/env bash
set -eu

export AQUA_GLOBAL_CONFIG="$HOME/aqua.yaml"
export PATH="${AQUA_ROOT_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/aquaproj-aqua}/bin:$HOME/.local/bin:$PATH"

# Install safety-net PATH wrappers for qsub/sbatch/colab (uninstalled CLIs
# return exit 127; tools removed via `exp-gate install-wrappers --remove` stay
# disabled), and warm uv's script environment for exp-gate.
if command -v uv >/dev/null 2>&1 && [ -x "$HOME/.local/bin/exp-gate" ]; then
    "$HOME/.local/bin/exp-gate" install-wrappers --auto
fi
