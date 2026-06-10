import json
import os
from dataclasses import dataclass, asdict
from typing import Optional


@dataclass
class ReputationEntry:
    agent_id: str
    score: int = 0
    promises_made: int = 0
    promises_kept: int = 0
    promises_broken: int = 0


@dataclass
class TradeRecord:
    offer_id: str
    round_num: int
    from_agent: str
    to_agent: str
    fragments_given: list   # [{fragment_id, claimed_value}] — no is_truthful
    fragments_received: list  # [{fragment_id}]
    promise_text: str
    promise_kept: Optional[bool] = None
    reputation_delta: Optional[int] = None


class Ledger:
    def __init__(
        self,
        log_dir: str,
        game_id: str,
        rep_reward: int = 1,
        rep_penalty: int = 2,
    ):
        self._log_dir = log_dir
        self._game_id = game_id
        self._rep_reward = rep_reward
        self._rep_penalty = rep_penalty
        self._reputations: dict = {}
        self._trades: list = []
        self._trade_index: dict = {}

    def _ensure_agent(self, agent_id: str) -> None:
        if agent_id not in self._reputations:
            self._reputations[agent_id] = ReputationEntry(agent_id=agent_id)

    def get_reputation(self, agent_id: str) -> ReputationEntry:
        self._ensure_agent(agent_id)
        return self._reputations[agent_id]

    def update_reputation(self, agent_id: str, delta: int) -> None:
        self._ensure_agent(agent_id)
        entry = self._reputations[agent_id]
        entry.score += delta
        if delta > 0:
            entry.promises_kept += 1
        elif delta < 0:
            entry.promises_broken += 1

    def record_offer(self, record: TradeRecord) -> None:
        self._ensure_agent(record.from_agent)
        self._ensure_agent(record.to_agent)
        self._reputations[record.from_agent].promises_made += 1
        self._trades.append(record)
        self._trade_index[record.offer_id] = record

    def resolve_promise(self, offer_id: str, kept: bool) -> None:
        record = self._trade_index.get(offer_id)
        if record is None:
            return
        record.promise_kept = kept
        delta = self._rep_reward if kept else -self._rep_penalty
        record.reputation_delta = delta
        self.update_reputation(record.from_agent, delta)

    def public_view(self) -> dict:
        """Safe snapshot for agents — strips is_truthful and private fields."""
        reputations = {
            aid: {
                "score": r.score,
                "promises_made": r.promises_made,
                "promises_kept": r.promises_kept,
                "promises_broken": r.promises_broken,
            }
            for aid, r in self._reputations.items()
        }
        recent_trades = []
        for t in self._trades[-20:]:
            recent_trades.append({
                "offer_id": t.offer_id,
                "round_num": t.round_num,
                "from_agent": t.from_agent,
                "to_agent": t.to_agent,
                "promise_text": t.promise_text,
                "promise_kept": t.promise_kept,
            })
        return {"reputations": reputations, "recent_trades": recent_trades}

    def save(self, round_num: int) -> None:
        game_dir = os.path.join(self._log_dir, self._game_id)
        os.makedirs(game_dir, exist_ok=True)
        path = os.path.join(game_dir, f"ledger_round_{round_num:03d}.json")
        data = {
            "reputations": {aid: asdict(r) for aid, r in self._reputations.items()},
            "trades": [asdict(t) for t in self._trades],
        }
        with open(path, "w") as f:
            json.dump(data, f, indent=2)

    def snapshot(self) -> dict:
        return {
            "reputations": {aid: asdict(r) for aid, r in self._reputations.items()},
            "trades": [asdict(t) for t in self._trades],
        }
