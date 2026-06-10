# Whisper Market

A multi-agent simulation where AI agents trade fragments of a hidden 12-character secret code.
Information is **non-rivalrous** — sharing a fragment doesn't remove it from the sharer.
The only leverage is being first to know something, being trusted, and choosing what to reveal, hide, or lie about.

## Concept

- A **secret 12-char code** is split into overlapping 3-char fragments (F1–F6).
- Each fragment is distributed to specific agents; **no agent starts with the full code**.
- Each round agents can: send messages, make offers (giving fragments truthfully or with a fake value), accept offers, make promises, and submit a code attempt.
- **Scoring**: partial credit per correct character position. Win = all 12 correct.
- **Lying** is free but exposed by the referee — a lie immediately triggers a reputation penalty (`-2`).
- **Reputation** is public and drives trust dynamics. Honored promises earn `+1`, broken promises `-2`.

## Architecture

| File | Role |
|---|---|
| `config.py` | Game configuration dataclass |
| `llm.py` | `LLMClient` ABC + `QwenClient` (Alibaba/DashScope) + `AnthropicClient` + `BudgetTracker` |
| `ledger.py` | Persistent reputation + trade/promise history |
| `bus.py` | `MessageBus` — routes messages and offers between agents per round |
| `agent.py` | Agent wrapper: one LLM call per round, JSON action parsing, retry + fallback |
| `referee.py` | Fragment generation/distribution/scoring + 4-phase round loop |
| `dashboard.py` | Generates a self-contained HTML trust-network visualisation |
| `main.py` | CLI entry point |
| `api.py` | FastAPI backend for Alibaba Cloud deployment |
| `tests/test_core.py` | 30+ unit tests — **zero LLM calls** |

## Setup

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure API key (copy and edit)
cp .env.example .env
# Edit .env and set QWEN_API_KEY (Alibaba Cloud) or ANTHROPIC_API_KEY

# 3. Export environment variables
export $(grep -v '^#' .env | xargs)
```

## Run

```bash
# Default: 3 agents, 5 rounds
python main.py

# Scale up
python main.py --num-agents 10 --num-rounds 20 --budget 5.0

# Use a more powerful model
python main.py --model qwen-max --num-agents 5

# Reproducible run (fixed seed)
python main.py --seed 42

# Specify output dashboard location
python main.py --output-html my_game.html
```

## Replay Mode

Every round is logged to `game_logs/<game_id>/round_NNN.json`.
Replay a previous game with **no LLM calls** (safe for live demos):

```bash
python main.py --replay game_logs/a1b2c3d4
```

## API Server (Alibaba Cloud)

```bash
# Start the server
uvicorn api:app --host 0.0.0.0 --port 8000

# Start a game
curl -X POST http://localhost:8000/game/start \
  -H "Content-Type: application/json" \
  -d '{"num_agents": 5, "num_rounds": 10, "model": "qwen-turbo", "budget_usd": 2.0}'
# Returns: {"game_id": "a1b2c3d4", "message": "Game started in background"}

# Poll status
curl http://localhost:8000/game/a1b2c3d4/status

# Get full replay data (JSON)
curl http://localhost:8000/game/a1b2c3d4/replay

# Get the HTML dashboard directly
curl http://localhost:8000/game/a1b2c3d4/dashboard -o dashboard.html

# Health check
curl http://localhost:8000/health

# List all games
curl http://localhost:8000/games
```

## Run Tests

```bash
# All 30+ deterministic tests — zero LLM calls needed
python -m pytest tests/ -v

# With coverage
pip install pytest-cov
python -m pytest tests/ -v --cov=. --cov-report=term-missing
```

## Fragment System

For a 12-char secret with `fragment_length=3` and `fragment_stride=2`:

```
Position: 0  1  2  3  4  5  6  7  8  9  10 11
          [─────F1─────]
                [─────F2─────]
                      [─────F3─────]
                            [─────F4─────]
                                  [─────F5─────]
                                     [─────F6─────]
```

Overlapping fragments mean consecutive ones share characters — distribution is designed so that reconstructing the full secret requires collecting from multiple agents.

## Agent Dispositions

Agents are assigned one of six dispositions, cycling through the population:

1. **Cautious and trust-building** — slow, reliable alliances
2. **Ruthless and opportunistic** — exploit information asymmetries
3. **Forms long-term alliances** — protect partners at short-term cost
4. **Exploits then exits** — extract value then defect
5. **Paranoid and deceptive** — share false fragments to mislead
6. **Generous information broker** — share freely to build wide network

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `QWEN_API_KEY` | Yes* | Alibaba Cloud DashScope API key |
| `QWEN_BASE_URL` | No | DashScope endpoint (default provided) |
| `ANTHROPIC_API_KEY` | Yes* | Anthropic API key (alternative to Qwen) |

*One of `QWEN_API_KEY` or `ANTHROPIC_API_KEY` must be set.

## Dashboard

The generated HTML file is fully self-contained (loads vis.js from CDN — **requires internet in browser**).

- **Nodes**: agents; size ∝ score; color: green = positive rep, red = negative, grey = neutral
- **Edges**: per trading pair; thickness = trade volume; color: green = mostly honest, red = mostly broken promises
- **Round slider**: scrub through game history to watch the trust network evolve
- **Left panel**: live scores with progress bars
- **Right panel**: trade log with promise verdicts
- **Budget bar**: tracks API spend vs. cap

## Scaling

```bash
# 10 agents, 20 rounds — scales up cleanly
python main.py --num-agents 10 --num-rounds 20 --budget 5.0

# 20 agents — full network
python main.py --num-agents 20 --num-rounds 30 --budget 15.0

# Per-agent model assignment (edit config directly or extend CLI)
# See config.py: Config(model_assignment={"Agent_0": "qwen-max", ...})
```

## Alibaba Cloud Deployment Notes

1. The FastAPI server (`api.py`) uses `uvicorn` — deploy to ECS or Function Compute.
2. Set `QWEN_API_KEY` as an environment variable on the instance.
3. The default Qwen model `qwen-turbo` is the most cost-efficient. Use `qwen-max` for better reasoning.
4. Budget cap (`--budget`) prevents runaway costs — the game halts hard if exceeded.
5. All game logs are written to `game_logs/` — mount persistent storage for production use.
