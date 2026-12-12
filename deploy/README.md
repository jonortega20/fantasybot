# Autonomous deployment (VPS or local)

Leave FantasyBot running on its own on top of [Hermes Agent](https://hermes-agent.nousresearch.com):
it reviews daily, decides, acts, and **bids at the last minute** when the market closes.
Single-user (self-host). Container-per-user is a future step.

## Requirements
- Linux (including 64-bit Raspberry Pi OS and Ubuntu 22/24), macOS, or WSL2.
- Python 3.11 or newer and `curl`.
- A ChatGPT/Codex subscription supported by Hermes, or another configured LLM
  provider.
- Your LALIGA Fantasy account (Google login).

## Raspberry Pi + OpenAI Codex (recommended)

Use a 64-bit Raspberry Pi OS image (`aarch64`) and run the installer from an
interactive SSH session:

```bash
git clone <repo> fantasybot && cd fantasybot
LLM_PROVIDER=openai-codex bash deploy/install.sh
```

When `hermes model` opens, choose **ChatGPT or Codex Subscription**. Hermes prints
a URL and a one-time device code; open the URL on your phone or computer, sign in,
and enter the code. The Raspberry Pi does not need a desktop browser or an OpenAI
API key. Hermes stores the resulting credentials in `~/.hermes/auth.json`.

The script installs Hermes and the `fantasybot` CLI, copies the agent (`SOUL.md`,
`fantasy-manager` skill, `USER.md`, `MEMORY.md`), sets up the **gateway** and creates
two crons:
- **`fantasy-daily`** (07:00 UTC by default): agent review + actions.
- **`fantasy-bids`** (20:15 UTC): bids right at the close according to the agent's plan.

On Linux, the installer also enables systemd user lingering when possible, so
the Hermes gateway continues running after the SSH session ends. Re-running the
installer with an already configured model can skip the OAuth wizard:

```bash
LLM_PROVIDER=preconfigured bash deploy/install.sh
```

Set `ENABLE_LINGER=0` if another service manager keeps the gateway alive or you
do not want the installer to enable lingering.

### Other model providers

Choose any provider supported by Hermes interactively:

```bash
LLM_PROVIDER=interactive bash deploy/install.sh
```

Without `LLM_PROVIDER`, an exported Anthropic key selects Claude directly
(model `anthropic/claude-sonnet-5`, override with `MODEL`); with no key, the
installer falls back to the Codex login above:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
bash deploy/install.sh
```

Adjust the schedules with the `REVIEW_CRON` / `BID_CRON` variables (cron format, in UTC).
`BID_CRON` should land ~5-15 min before the market closes (the script waits
only until the last moment by reading the real time).

## LALIGA login (one time)

```bash
fantasybot login                       # prints the login URL
# log in with Google; in DevTools > Network (Preserve log) copy the
# 'authredirect://...' URL from the request that shows "(canceled)"
fantasybot login "authredirect://...?code=..."
chmod 600 tokens.json
```

The `refresh_token` lasts 90 days; the CLI renews it on its own. Test: `fantasybot agent --json`.

## Operation

```bash
hermes cron list                 # view the crons and their next run
hermes cron run fantasy-daily    # force a review now (on the next tick)
hermes insights --days 1         # tokens and cost for the day
fantasybot bid-plan              # view the pending last-minute bids
journalctl -u hermes-gateway -f  # gateway logs
```

## Watch a run (Mission Control)

To watch the agent's cycle live (or record a demo), bring up the UI and open it
over an SSH tunnel (it binds to `127.0.0.1`, never in the open):

```bash
# on the VPS:
fantasybot watch --hermes        # brings up the UI and fires the Hermes brain
# on your machine, in another terminal:
ssh -L 9137:127.0.0.1:9137 root@your-vps
# then open http://127.0.0.1:9137
```

`watch` with no flags only monitors: leave the UI open and you'll see the next cron
cycle. `--run` fires the deterministic agent (no LLM) instead of Hermes.

## Security
- `tokens.json`, `.state/`, `.cache/`, `.env` are in `.gitignore`. The API key lives
  only in the server's `~/.hermes/.env`. OAuth credentials live in
  `~/.hermes/auth.json`. Treat both `tokens.json` and `auth.json` like passwords.
- The gateway running as root is acceptable on a dedicated VPS/LXC; on bare metal, consider
  a dedicated unprivileged user. This is the recommended setup on a Raspberry Pi.
