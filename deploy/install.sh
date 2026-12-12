#!/usr/bin/env bash
# Installer for fantasybot + Hermes for a single-user deployment (Linux/VPS/macOS).
# Autonomous: installs Hermes, the CLI, configures an LLM provider, then sets up
# the gateway and crons. Raspberry Pi OS 64-bit (aarch64) is supported.
# Uses sudo only when needed (to install the CLI in /usr/local/bin and the system
# gateway). Idempotent where possible.
#
# Optional parameters (with default values):
#   LLM_PROVIDER (anthropic if ANTHROPIC_API_KEY is set, else openai-codex),
#   MODEL (provider-specific), BIN_DIR, REVIEW_CRON ("0 7 * * *"),
#   BID_CRON ("15 20 * * *"), ENABLE_LINGER (1)
#
# LLM_PROVIDER values:
#   anthropic     Anthropic API key; requires ANTHROPIC_API_KEY
#   openai-codex  interactive ChatGPT/Codex OAuth device login
#   interactive   choose any provider with `hermes model`
#   preconfigured keep the existing Hermes provider/model configuration
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
# An exported Anthropic key keeps the original `export ANTHROPIC_API_KEY; install.sh`
# recipe working; without one, default to the keyless Codex OAuth login.
if [ -z "${LLM_PROVIDER:-}" ]; then
  if [ -n "${ANTHROPIC_API_KEY:-}" ]; then LLM_PROVIDER=anthropic; else LLM_PROVIDER=openai-codex; fi
fi
MODEL="${MODEL:-}"
REVIEW_CRON="${REVIEW_CRON:-0 7 * * *}"
BID_CRON="${BID_CRON:-15 20 * * *}"
ENABLE_LINGER="${ENABLE_LINGER:-1}"

echo "== 1/7  Checking platform =="
OS="$(uname -s)"; ARCH="$(uname -m)"
case "$OS" in
  Linux|Darwin) ;;
  *) echo "Unsupported OS: $OS (use Linux, macOS or WSL2)." >&2; exit 1 ;;
esac
case "$ARCH" in
  aarch64|arm64|x86_64|amd64) ;;
  *) echo "Warning: untested architecture: $ARCH" >&2 ;;
esac
command -v python3 >/dev/null 2>&1 || { echo "python3 is required." >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "curl is required." >&2; exit 1; }
python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' \
  || { echo "Python 3.11 or newer is required." >&2; exit 1; }
echo "   $OS/$ARCH with $(python3 --version)"

echo "== 2/7  Installing Hermes Agent =="
command -v hermes >/dev/null 2>&1 \
  || curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash -s -- --skip-setup
HERMES_BIN="$(command -v hermes 2>/dev/null || true)"
if [ -z "$HERMES_BIN" ] && [ -x "$HOME/.local/bin/hermes" ]; then
  HERMES_BIN="$HOME/.local/bin/hermes"
fi
[ -n "$HERMES_BIN" ] || {
  echo "Hermes was installed but its executable was not found." >&2
  echo "Reload your shell and run the installer again." >&2
  exit 1
}

echo "== 3/7  Installing the fantasybot CLI =="
BIN_DIR="${BIN_DIR:-/usr/local/bin}"; SUDO=""
if [ ! -w "$BIN_DIR" ]; then
  if [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1; then
    SUDO="sudo"
  else
    BIN_DIR="$HOME/.local/bin"; mkdir -p "$BIN_DIR"
    echo "   (no permission on /usr/local/bin → using $BIN_DIR; add it to your PATH if needed)"
  fi
fi
$SUDO tee "$BIN_DIR/fantasybot" >/dev/null <<EOF
#!/bin/bash
cd "$REPO_DIR" && exec python3 -m fantasybot "\$@"
EOF
$SUDO chmod +x "$BIN_DIR/fantasybot"
"$BIN_DIR/fantasybot" --help >/dev/null && echo "   CLI OK."

echo "== 4/7  Configuring the LLM provider ($LLM_PROVIDER) =="
case "$LLM_PROVIDER" in
  openai-codex)
    if [ ! -t 0 ]; then
      echo "OpenAI Codex setup needs an interactive terminal for OAuth." >&2
      echo "Run this installer from an SSH session, or configure Hermes first and" >&2
      echo "rerun with LLM_PROVIDER=preconfigured." >&2
      exit 1
    fi
    echo "   In the wizard, choose 'ChatGPT or Codex Subscription'."
    echo "   On a headless Raspberry Pi, open the displayed URL on another device"
    echo "   and enter its one-time code. No OpenAI API key is required."
    "$HERMES_BIN" model
    ;;
  anthropic)
    : "${ANTHROPIC_API_KEY:?export ANTHROPIC_API_KEY before running}"
    mkdir -p "$HERMES_HOME"
    touch "$HERMES_HOME/.env"; chmod 600 "$HERMES_HOME/.env"
    grep -q '^ANTHROPIC_API_KEY=' "$HERMES_HOME/.env" 2>/dev/null \
      || printf 'ANTHROPIC_API_KEY=%s\n' "$ANTHROPIC_API_KEY" >> "$HERMES_HOME/.env"
    "$HERMES_BIN" config set model.provider anthropic >/dev/null
    "$HERMES_BIN" config set model.default "${MODEL:-anthropic/claude-sonnet-5}" >/dev/null
    "$HERMES_BIN" config set model.base_url https://api.anthropic.com >/dev/null
    ;;
  interactive)
    [ -t 0 ] || { echo "Interactive provider setup requires a terminal." >&2; exit 1; }
    "$HERMES_BIN" model
    ;;
  preconfigured)
    echo "   Keeping the existing Hermes provider and model configuration."
    ;;
  *)
    echo "Unsupported LLM_PROVIDER: $LLM_PROVIDER" >&2
    echo "Use openai-codex, anthropic, interactive or preconfigured." >&2
    exit 1
    ;;
esac

echo "== 5/7  Copying agent assets =="
mkdir -p "$HERMES_HOME/skills" "$HERMES_HOME/scripts"
cp "$REPO_DIR/hermes/SOUL.md" "$REPO_DIR/hermes/USER.md" "$REPO_DIR/hermes/MEMORY.md" "$HERMES_HOME/"
cp -r "$REPO_DIR/hermes/skills/fantasy-manager" "$HERMES_HOME/skills/"
printf '#!/bin/bash\nfantasybot bid-run\n' > "$HERMES_HOME/scripts/bid-run.sh"
chmod +x "$HERMES_HOME/scripts/bid-run.sh"

echo "== 6/7  Gateway (so the crons can fire) =="
if [ "$(id -u)" = "0" ]; then
  "$HERMES_BIN" gateway install --system --run-as-user root 2>&1 | tail -2
else
  "$HERMES_BIN" gateway install 2>&1 | tail -2
fi

# User-level systemd services stop after logout unless lingering is enabled.
# This is normally needed on a headless Raspberry Pi. Failure is non-fatal so
# systems without systemd (macOS/WSL variants) still install cleanly.
if [ "$ENABLE_LINGER" = "1" ] && [ "$OS" = "Linux" ] \
    && [ "$(id -u)" != "0" ] && command -v loginctl >/dev/null 2>&1; then
  CURRENT_USER="$(id -un)"
  LINGER_STATE="$(loginctl show-user "$CURRENT_USER" -p Linger --value 2>/dev/null || true)"
  if [ "$LINGER_STATE" != "yes" ]; then
    if command -v sudo >/dev/null 2>&1; then
      echo "   Enabling systemd linger so Hermes keeps running after logout..."
      sudo loginctl enable-linger "$CURRENT_USER" \
        || echo "   Warning: could not enable linger; run 'loginctl enable-linger $CURRENT_USER' as root." >&2
    else
      echo "   Warning: run 'loginctl enable-linger $CURRENT_USER' as root" >&2
      echo "   so the gateway keeps running after logout." >&2
    fi
  fi
fi

echo "== 7/7  Crons (daily review + bids at the close) =="
"$HERMES_BIN" cron list 2>/dev/null | grep -q fantasy-daily || \
  "$HERMES_BIN" cron create "$REVIEW_CRON" "Run your LALIGA Fantasy manager routine (fantasy-manager skill): review with fantasybot agent --json, set the best lineup, schedule the bids worth making with bid-plan using a sensible cap, handle sales and clause buyouts with judgment, and update your memory. Be concise." --skill fantasy-manager --name fantasy-daily >/dev/null
"$HERMES_BIN" cron list 2>/dev/null | grep -q fantasy-bids || \
  "$HERMES_BIN" cron create "$BID_CRON" --no-agent --script bid-run.sh --name fantasy-bids >/dev/null
"$HERMES_BIN" cron list 2>&1 | grep -E "Name:|Schedule:|Next run:"

cat <<'EOF'

== TODO: LALIGA login (one time) ==
  fantasybot login                       # prints the login URL
  # log in with Google; in DevTools > Network copy the 'authredirect://' URL
  # from the "(canceled)" request
  fantasybot login "authredirect://...?code=..."
  chmod 600 tokens.json

Then: fantasybot agent --json  (should return the report). Done!
EOF
