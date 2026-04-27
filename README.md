# Jackbox-Neuro

Quiplash-style party game where **Neuro-sama hosts** and **Twitch chat plays**.
Neuro authors prompts, picks the funniest answers from a chat shortlist, and
chat votes for the round winner. ELO tracks the funniest chatters across
rounds (and could carry over to future Jackbox-style games).

Live demo: **https://quiplash.reyvon.gay/**

## How it works

```
PROMPT  →  COLLECT (20s)  →  SHORTLIST  →  NEURO_PICK  →  READ  →  VOTE (15s)  →  RESULTS  →  loop
```

- **PROMPT** — Neuro authors the round's question via the Game SDK
  (`submit_prompt` action). Falls back to a built-in bank if she doesn't act
  in time.
- **COLLECT** — chat submits with `!q <answer>`. Last answer wins; one per chatter.
- **SHORTLIST** — server picks N candidates (default 8): top by ELO + 2
  newcomer slots so new chatters can break in.
- **NEURO_PICK** — Neuro is forced to pick the funniest M (3–5) via
  `pick_answers`. 10s timeout, retry once with `priority: critical`, then fall
  back to top-M-by-ELO.
- **READ** — overlay shows numbered cards; Neuro reads them on stream.
- **VOTE** — chat votes with `!v <n>` (can't vote for own answer).
- **RESULTS** — Elo update + leaderboard.

## Running it

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env
```

You need a Neuro Game SDK runtime listening at `NEURO_SDK_WS_URL`. Three options:

### Option 1 — Tony (recommended for testing)

[Tony](https://github.com/Pasu4/neuro-api-tony) is the official-ish GUI mock
for the Neuro Game SDK. Manual action triggering, schema validation, the
works.

```bash
pip install neuro-api-tony
neuro-api-tony     # runs on ws://localhost:8000
```

### Option 2 — Headless mock (no GUI, good for CI / quick smoke tests)

```bash
python scripts/mock_neuro_server.py
```

Picks plausible canned payloads automatically.

### Option 3 — Real Neuro

Set `NEURO_SDK_WS_URL=ws://your-neuro-runtime:port` in `.env`.

### Then run the game

In another terminal:

```bash
HTTP_PORT=8080 python -m jackbox_neuro.main
```

Open **http://127.0.0.1:8080/** for the overlay. (Use `HTTP_PORT=8080` if
your Neuro mock is on `:8000`, which is the default.)

## OBS browser source

Add a Browser Source pointing at `http://127.0.0.1:8080/` (or
`https://quiplash.reyvon.gay/` for the live deploy). 1280×720 looks great
and letterboxes cleanly over a webcam.

## Driving the game without Twitch

`CHAT_BACKEND=mock` (the default) accepts injected messages over HTTP:

```bash
curl -X POST http://127.0.0.1:8080/mock/chat \
  -H 'content-type: application/json' \
  -d '{"user_id":"alice","user":"Alice","text":"!q the spicy mayo of regret"}'
```

There's also a `fake_chat_bot.py` script (in `scripts/`) that drives the game
on its own — see the deployment section. Useful locally too:

```bash
python scripts/fake_chat_bot.py --target http://127.0.0.1:8080
```

## Twitch (real chat)

```ini
CHAT_BACKEND=twitch
TWITCH_OAUTH_TOKEN=oauth:...
TWITCH_BOT_NICK=your_bot
TWITCH_CHANNEL=your_channel
```

```bash
pip install '.[twitch]'
python -m jackbox_neuro.main
```

The Twitch adapter is a stub — it works, but it isn't exercised in the
demo path. Use a throwaway channel first.

## Tunables (`.env`)

| Var | Default | Notes |
|---|---|---|
| `COLLECT_SECONDS` | 20 | answer window |
| `VOTE_SECONDS` | 15 | voting window |
| `RESULTS_SECONDS` | 10 | results display |
| `SHORTLIST_SIZE` | 8 | candidates Neuro reads |
| `NEWCOMER_SLOTS` | 2 | reserved for low-ELO chatters |
| `NEURO_PICK_TIMEOUT` | 20 | per attempt; we try twice |
| `NEURO_PROMPT_TIMEOUT` | 15 | falls back to prompt bank |
| `ELO_K` | 32 | K-factor |
| `STARTING_ELO` | 1000 | new chatter rating |
| `NEWCOMER_ELO_THRESHOLD` | 1050 | below this = newcomer slot |

## Content filtering

`src/jackbox_neuro/filters.py` defines a `ContentFilter` ABC. Default impl
is `PassthroughFilter` — accepts everything except empty/over-length. Wire
in real moderation by implementing `ContentFilter.check()` and swapping it
in `main.py`. Filters apply to:

- chat submissions (`!q ...`)
- the prompt Neuro generates (before broadcast)
- composable via `CompositeFilter([f1, f2, ...])`

## Deployment (`quiplash.reyvon.gay`)

Deployed to the same Hetzner box as `reyvon.gay`. Caddy fronts everything
with auto-SSL; systemd runs three processes.

| Component | What it is | Where |
|---|---|---|
| `jackbox-neuro.service` | the game (uvicorn on `127.0.0.1:8080`) | `/opt/jackbox-neuro` |
| `jackbox-neuro-mock.service` | headless mock Neuro WS on `127.0.0.1:8000` | same |
| `jackbox-neuro-fakechat.service` | fake chat bot keeping the public demo alive | same |
| Caddy site | `quiplash.reyvon.gay` → `127.0.0.1:8080` | `/etc/caddy/Caddyfile` |

The fake chat bot (`scripts/fake_chat_bot.py`) polls `/state` and per round
posts 6–14 staggered submissions during collect and 10–20 weighted votes
during the vote window — so the public demo always looks lively.

### First-time setup

```bash
# 1. Push code + run setup on the server (creates venv, installs systemd units)
./deploy.sh && ./deploy.sh setup

# 2. SSH in and wire Caddy
ssh root@88.99.168.111
cat /opt/jackbox-neuro/Caddyfile.snippet >> /etc/caddy/Caddyfile
systemctl reload caddy

# 3. Start the services
systemctl start jackbox-neuro-mock jackbox-neuro jackbox-neuro-fakechat
journalctl -u jackbox-neuro -f
```

Visit `https://quiplash.reyvon.gay/`.

### Re-deploys

```bash
./deploy.sh           # rsync + pip install -e . + restart all three services
./deploy.sh restart   # restart only
./deploy.sh logs      # tail journalctl
```

Static assets (`overlay.html`, `overlay.css`, `overlay.js`) are served
no-cache and cache-busted via mtime query strings, so client browsers pick
up changes immediately on next refresh.

### Switching from mock Neuro to real Neuro

Edit `/opt/jackbox-neuro/.env`:

```
NEURO_SDK_WS_URL=ws://your-real-neuro-host:port
```

Then disable the mock and the fake chat bot (real Neuro + real Twitch want
nothing to do with them) and restart the game:

```bash
systemctl disable --now jackbox-neuro-mock jackbox-neuro-fakechat
systemctl restart jackbox-neuro
```

## Project layout

```
src/jackbox_neuro/
  config.py        env vars / tunables
  db.py            SQLite + DAO
  elo.py           multi-player Elo
  filters.py       moderation plumbing
  prompts.py       fallback prompt bank
  neuro_client.py  Neuro Game SDK WS client
  game.py          phase state machine
  server.py        FastAPI overlay + mock chat
  main.py          entry point
  chat/
    base.py        ChatAdapter ABC
    mock.py        HTTP-injected adapter (default)
    twitch.py      twitchio adapter (stub, env-gated)
scripts/
  mock_neuro_server.py   headless Neuro mock
  fake_chat_bot.py       fake chatters for the public demo
  server-setup.sh        idempotent first-run setup on the server
systemd/
  jackbox-neuro.service           main game
  jackbox-neuro-mock.service      headless Neuro mock
  jackbox-neuro-fakechat.service  fake chat bot (demo only)
static/
  overlay.html / .css / .js
deploy.sh                rsync + restart
Caddyfile.snippet        site block to append to /etc/caddy/Caddyfile
```

---

## How we use the Neuro Game SDK

The game is the WebSocket **client**; it connects outbound to whatever runtime
is listening at `NEURO_SDK_WS_URL` (Neuro herself, Tony, our headless mock).
Everything below speaks the protocol from
[VedalAI/neuro-game-sdk](https://github.com/VedalAI/neuro-game-sdk/blob/main/API/SPECIFICATION.md).

### Per-round timeline

Every round we make these calls in this order. All `silent: true` context
messages are background memory hydration; `silent: false` is where we
actively prompt her to speak.

#### 1. `PROMPT` phase — Neuro authors the question

| Call | Payload |
|---|---|
| `actions/register` | `submit_prompt`, schema `{prompt: string (4–200 chars)}` |
| `actions/force` | `query: "You're hosting Quiplash. Write a funny prompt for chat to answer. One sentence; no quotation marks; under 120 chars."` · `priority: high` · `timeout: 15s` · `ephemeral_context: true` |
| receive `action` | her chosen prompt — validated, sanitized through the content filter |
| `action/result` | always `success: true` (returning `false` inside an `actions/force` causes Neuro to retry the entire force; we surface validation errors via `message` instead) |
| `actions/unregister` | drop `submit_prompt` |

If she doesn't respond in `NEURO_PROMPT_TIMEOUT` (15s default), we fall back
to a built-in 20-prompt bank (`prompts.py`).

#### 2. `COLLECT` begins

```
context (silent=true): "Round started. Prompt: <X>. Chat has 20s to submit answers via !q."
```

She knows the round started but isn't expected to react.

#### 3. `NEURO_PICK` — she picks the funniest

| Call | Payload |
|---|---|
| `context` (silent=true) | the prompt + the numbered shortlist (chat answers, ELO-weighted + 2 newcomer slots) |
| `actions/register` | `pick_answers`, schema `{indices: int[2..6], commentary: string?}` |
| `actions/force` | `query: "Pick the M funniest answers from the shortlist."` · `state: <JSON of full round state>` · `priority: high` · `timeout: 10s` |
| (retry once with `priority: critical` if she didn't pick) | |
| receive `action` | parsed indices + optional commentary |
| `actions/unregister` | drop `pick_answers` |

If she times out twice, top-M-by-ELO is auto-picked.

#### 4. `READ` — she reads them aloud (key moment)

```
context (silent=FALSE): "Reading the picks now:
1) <answer 1>
2) <answer 2>
3) <answer 3>"
```

`silent: false` is the only place she's actively prompted to speak besides
`submit_prompt`. ~6–10s read window.

#### 5. `VOTE` begins

```
context (silent=true): "Voting open for 15s. Chat votes with !v <number>."
```

#### 6. `RESULTS` — she announces (silent=false)

```
context (silent=FALSE): "Winner: <name> with \"<answer>\" (N votes). They gain X ELO."
```

If no votes were cast: `"No votes this round, no winner."`

### What she has visibility into

- The current round's prompt + shortlist (during pick — anonymized, text only)
- The picks she chose, with full text (during read)
- The final winner + ELO delta (during results)

### What she doesn't have (deliberate scope)

- Cross-round memory — every round is `ephemeral_context: true`. She doesn't
  see who won last round, who's leading, or repeat finalists.
- Author names during the pick stage (kept anonymous so judging stays
  merit-based).
- An open `comment` action for unprompted riffing during dead air.
- Phonetic guidance for Twitch usernames.

These are easy to add later — see `game.py` for the call sites.

### Why we always reply `success: true` to `action`

Per the SDK spec, replying `success: false` to an action received via
`actions/force` causes Neuro to **retry the entire force**, which can
deadlock if the cause is malformed JSON or a schema mismatch on her side.
We accept the action, surface validation issues through the optional
`message` field, and let the game state machine fall back if the payload
is unusable. Source: SDK spec note on action result handling.
