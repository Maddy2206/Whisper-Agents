"""
FastAPI backend — Whisper Market.

Run:  uvicorn api:app --host 0.0.0.0 --port 8000
Open: http://localhost:8000
"""

import asyncio
import json
import os
import threading
import uuid
from dataclasses import asdict
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import Config
from main import run_game, replay_from_log
from dashboard import generate_dashboard


app = FastAPI(title="Whisper Market", version="1.0.0")

# Mount frontend directory for static assets
_frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
if os.path.isdir(_frontend_dir):
    app.mount("/static", StaticFiles(directory=_frontend_dir), name="static")

# ---------------------------------------------------------------------------
# In-memory game store
# Each entry: {status, result, error, event_log, rounds_completed}
# ---------------------------------------------------------------------------
_game_store: dict = {}
_store_lock = threading.Lock()


def _new_store_entry() -> dict:
    return {
        "status": "running",
        "result": None,
        "error": None,
        "event_log": [],   # every emitted event, appended in-order
        "rounds_completed": 0,
    }


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------

# Curated text-generation models with metadata
# (filtered from the full model list — excludes image/audio/embedding/TTS/MT)
CURATED_MODELS = [
    {"id": "qwen-flash",        "tier": "fast",      "desc": "Very fast & cheap"},
    {"id": "qwen-turbo",        "tier": "fast",      "desc": "Fast, cost-efficient"},
    {"id": "qwen-plus",         "tier": "balanced",  "desc": "Balanced performance/cost"},
    {"id": "qwen-max",          "tier": "powerful",  "desc": "Most capable standard Qwen"},
    {"id": "qwen3-8b",          "tier": "fast",      "desc": "Qwen3 8B open-source"},
    {"id": "qwen3-14b",         "tier": "balanced",  "desc": "Qwen3 14B balanced"},
    {"id": "qwen3-32b",         "tier": "powerful",  "desc": "Qwen3 32B strong reasoning"},
    {"id": "qwen3-max",         "tier": "powerful",  "desc": "Qwen3 most capable"},
    {"id": "qwen3.5-flash",     "tier": "fast",      "desc": "Qwen3.5 generation flash"},
    {"id": "qwen3.5-plus",      "tier": "balanced",  "desc": "Qwen3.5 generation plus"},
    {"id": "qwen3.6-flash",     "tier": "fast",      "desc": "Qwen3.6 generation flash"},
    {"id": "qwen3.6-plus",      "tier": "balanced",  "desc": "Qwen3.6 generation plus"},
    {"id": "qwen3.7-max",       "tier": "best",      "desc": "Latest & most capable Qwen"},
    {"id": "qwen3.7-plus",      "tier": "balanced",  "desc": "Qwen3.7 balanced"},
    {"id": "deepseek-v3.2",     "tier": "powerful",  "desc": "DeepSeek V3.2 — top reasoning"},
    {"id": "deepseek-v4-flash", "tier": "fast",      "desc": "DeepSeek V4 Flash"},
    {"id": "deepseek-v4-pro",   "tier": "powerful",  "desc": "DeepSeek V4 Pro"},
    {"id": "kimi-k2.6",         "tier": "powerful",  "desc": "Kimi K2.6"},
    {"id": "glm-5.1",           "tier": "balanced",  "desc": "GLM 5.1"},
    {"id": "qwq-plus",          "tier": "reasoning", "desc": "QwQ+ chain-of-thought"},
    {"id": "ccai-pro",          "tier": "balanced",  "desc": "CCAI Pro"},
]

_available_model_ids: set = set()   # populated on first /models call


def _fetch_available_models() -> list:
    """Query the LLM endpoint once and cache results."""
    global _available_model_ids
    if _available_model_ids:
        return _available_model_ids

    qwen_key = os.environ.get("QWEN_API_KEY")
    qwen_url = os.environ.get("QWEN_BASE_URL",
                              "https://dashscope.aliyuncs.com/compatible-mode/v1")
    if not qwen_key:
        return set()
    try:
        from openai import OpenAI
        client = OpenAI(api_key=qwen_key, base_url=qwen_url)
        data = client.models.list().data
        _available_model_ids = {m.id for m in data}
    except Exception:
        _available_model_ids = set()
    return _available_model_ids


class StartRequest(BaseModel):
    num_agents: int = 3
    num_rounds: int = 8
    model: str = "qwen-turbo"           # fallback if agent_models is empty
    agent_models: list = []             # per-agent model list, len must == num_agents or 0
    budget_usd: float = 2.0
    round_delay_seconds: float = 5.0
    seed: Optional[int] = None


class GameStatus(BaseModel):
    game_id: str
    status: str
    winner: Optional[str] = None
    final_scores: dict = {}
    rounds_completed: int = 0
    budget_spent: float = 0.0
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def serve_frontend():
    path = os.path.join(_frontend_dir, "index.html")
    if not os.path.exists(path):
        return HTMLResponse("<h1>Frontend not found</h1><p>Run from the Whisper project root.</p>", status_code=404)
    with open(path, encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/health")
def health():
    return {"status": "ok", "service": "whisper-market"}


@app.get("/models")
def list_models():
    """Return curated text models filtered to those actually available on the endpoint."""
    available = _fetch_available_models()
    if available:
        result = [m for m in CURATED_MODELS if m["id"] in available]
    else:
        result = CURATED_MODELS   # fallback: return all curated models
    return result


@app.post("/game/start")
def start_game(req: StartRequest):
    """Start a new game. Returns game_id immediately; game runs in background."""
    game_id = str(uuid.uuid4())[:8]

    with _store_lock:
        _game_store[game_id] = _new_store_entry()

    def _emit(event):
        """Thread-safe append to event log."""
        with _store_lock:
            entry = _game_store.get(game_id)
            if entry is not None:
                entry["event_log"].append(event)
                if event and event.get("type") == "round_end":
                    entry["rounds_completed"] = event.get("round_num", 0)

    def _run():
        import random as _random
        if req.seed is not None:
            _random.seed(req.seed)
        try:
            # Build per-agent model assignment
            agent_ids = [f"Agent_{i}" for i in range(req.num_agents)]
            if req.agent_models and len(req.agent_models) == req.num_agents:
                model_assignment = dict(zip(agent_ids, req.agent_models))
            else:
                model_assignment = {}

            config = Config(
                num_agents=req.num_agents,
                num_rounds=req.num_rounds,
                default_model=req.model,
                budget_usd=req.budget_usd,
                round_delay_seconds=req.round_delay_seconds,
                model_assignment=model_assignment,
            )
            result = run_game(config, event_callback=_emit)
            with _store_lock:
                _game_store[game_id]["status"] = "finished"
                _game_store[game_id]["result"] = result
        except Exception as exc:
            import traceback
            err = traceback.format_exc()
            print(f"[Game {game_id}] ERROR: {err}")
            _emit({"type": "error", "message": str(exc)})
            _emit(None)  # close stream
            with _store_lock:
                _game_store[game_id]["status"] = "error"
                _game_store[game_id]["error"] = str(exc)

    threading.Thread(target=_run, daemon=True).start()
    return {"game_id": game_id, "message": "Game started"}


@app.get("/game/{game_id}/stream")
async def stream_game(game_id: str):
    """
    Server-Sent Events stream for a game.
    Replays all past events, then tails new ones.
    Reconnection-safe: cursor tracks position in event_log.
    """
    with _store_lock:
        if game_id not in _game_store:
            raise HTTPException(status_code=404, detail="Game not found")

    async def generator():
        cursor = 0
        idle_ticks = 0

        while True:
            with _store_lock:
                state = _game_store.get(game_id)

            if state is None:
                yield f"data: {json.dumps({'type': 'error', 'message': 'game not found'})}\n\n"
                return

            log = state["event_log"]
            new_events = log[cursor:]

            if new_events:
                idle_ticks = 0
                for event in new_events:
                    if event is None:
                        yield f"data: {json.dumps({'type': 'stream_end'})}\n\n"
                        return
                    yield f"data: {json.dumps(event, default=str)}\n\n"
                cursor = len(log)
            else:
                idle_ticks += 1
                if idle_ticks % 15 == 0:  # keepalive comment every ~4.5s
                    yield ": heartbeat\n\n"

                if state["status"] in ("finished", "error") and cursor >= len(log):
                    yield f"data: {json.dumps({'type': 'stream_end'})}\n\n"
                    return

            await asyncio.sleep(0.3)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Access-Control-Allow-Origin": "*",
        },
    )


@app.get("/game/{game_id}/status")
def get_status(game_id: str) -> GameStatus:
    with _store_lock:
        state = _game_store.get(game_id)

    if state is None:
        raise HTTPException(status_code=404, detail="Game not found")

    result = state.get("result")
    if result:
        return GameStatus(
            game_id=game_id,
            status=state["status"],
            winner=result.winner,
            final_scores=result.final_scores,
            rounds_completed=result.total_rounds,
            budget_spent=result.budget_spent,
        )
    return GameStatus(
        game_id=game_id,
        status=state["status"],
        rounds_completed=state.get("rounds_completed", 0),
        error=state.get("error"),
    )


@app.get("/game/{game_id}/replay")
def get_replay(game_id: str):
    with _store_lock:
        state = _game_store.get(game_id)

    if state is None:
        raise HTTPException(status_code=404, detail="Game not found")
    if state["status"] == "running":
        raise HTTPException(status_code=409, detail="Game still running")
    if state["status"] == "error":
        raise HTTPException(status_code=500, detail=state.get("error", "Unknown error"))

    return JSONResponse(content=asdict(state["result"]))


@app.get("/game/{game_id}/dashboard")
def get_dashboard_html(game_id: str):
    with _store_lock:
        state = _game_store.get(game_id)

    if state is None:
        raise HTTPException(status_code=404, detail="Game not found")
    if state["status"] != "finished":
        raise HTTPException(status_code=409, detail="Game not finished yet")

    result = state["result"]
    os.makedirs("output", exist_ok=True)
    path = os.path.join("output", f"dashboard_{game_id}.html")
    generate_dashboard(result, path)

    from fastapi.responses import FileResponse
    return FileResponse(path, media_type="text/html")


@app.get("/games")
def list_games():
    with _store_lock:
        return [
            {
                "game_id": gid,
                "status": s["status"],
                "rounds_completed": s.get("rounds_completed", 0),
                "winner": s["result"].winner if s.get("result") else None,
            }
            for gid, s in _game_store.items()
        ]
