#!/usr/bin/env bash
# Install Stargate (deps + the `stargate` command) and pre-download the default
# model so the first `stargate` run isn't a multi-GB stall.
#
#   macOS -> mlx-vlm + Gemma 4 E4B MLX weights + poppler (for pdf2image).
#            Stargate spawns `mlx_vlm.server` on demand per AI command, so
#            this script only has to lay down the bits.
#   Linux -> Ollama daemon + `ollama pull gemma4:e4b` + poppler-utils.
#
# Stargate does not support Windows.

set -e

HERE="$(cd "$(dirname "$0")" && pwd)"

# Install the package itself (deps + the `stargate` console command) from
# pyproject.toml. Editable so edits to a cloned checkout take effect without a
# reinstall.
pip install -e "$HERE"

DEFAULT_OLLAMA_MODEL="gemma4:e4b"
DEFAULT_MLX_MODEL="mlx-community/gemma-4-e4b-it-4bit"

install_macos() {
    echo "==> macOS detected; installing mlx-vlm and poppler"
    pip install "mlx-vlm" "huggingface_hub[cli]"
    if ! command -v pdftoppm >/dev/null 2>&1; then
        if command -v brew >/dev/null 2>&1; then
            brew install poppler
        else
            echo "  poppler not found and Homebrew is not installed;" >&2
            echo "  install poppler manually so pdf2image can rasterize PDFs." >&2
        fi
    fi

    echo "==> Pre-downloading default Gemma 4 E4B VL weights ($DEFAULT_MLX_MODEL)"
    python3 -m huggingface_hub.commands.huggingface_cli download "$DEFAULT_MLX_MODEL"

    cat <<EOF

Stargate is ready. Each \`stargate import\` or \`stargate watch\` run
will start mlx_vlm.server on 127.0.0.1:8080 in the background when it
needs the model, and SIGTERM it on exit. Read-only commands (query,
verify, undo, stats) never spin it up. Logs are written to
~/.stargate/logs/mlx.log.
EOF
}

install_linux() {
    echo "==> Linux detected; installing Ollama and poppler-utils"
    if ! command -v ollama >/dev/null 2>&1; then
        curl -fsSL https://ollama.com/install.sh | sh
    else
        echo "ollama already installed: $(ollama --version)"
    fi

    if ! command -v pdftoppm >/dev/null 2>&1; then
        if command -v apt-get >/dev/null 2>&1; then
            sudo apt-get update && sudo apt-get install -y poppler-utils
        else
            echo "  poppler-utils not found; install it via your package manager" >&2
            echo "  so pdf2image can rasterize PDFs." >&2
        fi
    fi

    echo "==> Pulling default model ($DEFAULT_OLLAMA_MODEL)"
    ollama pull "$DEFAULT_OLLAMA_MODEL"

    if command -v systemctl >/dev/null 2>&1 \
       && systemctl is-enabled ollama.service >/dev/null 2>&1; then
        echo "==> Disabling ollama.service so stargate owns the daemon lifecycle"
        sudo systemctl disable --now ollama.service \
            || echo "  (could not disable; stargate will detect the running daemon and skip its own spawn)"
    fi

    cat <<EOF

Stargate is ready. Each \`stargate import\` or \`stargate watch\` run
will start \`ollama serve\` on 127.0.0.1:11434 in the background when
it needs the model, and SIGTERM it on exit. Read-only commands (query,
verify, undo, stats) never spin it up. Logs are written to
~/.stargate/logs/ollama.log.
EOF
}

# The web UI is optional: `stargate serve` exposes its JSON API with or without
# a built bundle, and everything else works with no Node at all. So this step is
# skipped when npm is absent, and a failure here never fails the install.
build_web_ui() {
    [ -d "$HERE/web" ] || return 0
    if ! command -v npm >/dev/null 2>&1; then
        echo "==> Skipping the web UI: npm not found (\`stargate serve\` will still"
        echo "    serve its JSON API; run 'cd web && npm install && npm run build'"
        echo "    later to add the browser app)."
        return 0
    fi
    echo "==> Building the web UI (web/dist)"
    (cd "$HERE/web" && npm install --no-audit --no-fund && npm run build) \
        || echo "  web UI build failed; \`stargate serve\` will still serve its JSON API." >&2
}

case "$(uname -s)" in
    Darwin) install_macos ;;
    Linux)  install_linux ;;
    *)
        echo "Unsupported platform $(uname -s); stargate runs on macOS and Linux only." >&2
        exit 1
        ;;
esac

build_web_ui
