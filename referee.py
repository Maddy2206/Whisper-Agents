import json
import os
import random
import string
import uuid
from dataclasses import dataclass, asdict
from typing import Optional, Callable

from config import Config
from ledger import Ledger, TradeRecord
from bus import MessageBus, Message, Offer


# ---------------------------------------------------------------------------
# Pure deterministic functions — fully testable without LLM calls
# ---------------------------------------------------------------------------

def generate_secret(length: int = 12) -> str:
    chars = string.ascii_letters + string.digits
    return "".join(random.choices(chars, k=length))


def generate_fragments(secret: str, frag_len: int = 3, stride: int = 2) -> dict:
    fragments = {}
    idx = 1
    start = 0
    last_end = 0

    while start + frag_len <= len(secret):
        key = f"F{idx}"
        fragments[key] = secret[start : start + frag_len]
        last_end = start + frag_len
        start += stride
        idx += 1

    if last_end < len(secret):
        key = f"F{idx}"
        fragments[key] = secret[len(secret) - frag_len :]

    return fragments


def get_fragment_positions(secret_len: int, frag_len: int, stride: int) -> dict:
    positions = {}
    idx = 1
    start = 0
    last_end = 0

    while start + frag_len <= secret_len:
        key = f"F{idx}"
        positions[key] = (start, start + frag_len)
        last_end = start + frag_len
        start += stride
        idx += 1

    if last_end < secret_len:
        key = f"F{idx}"
        positions[key] = (secret_len - frag_len, secret_len)

    return positions


def distribute_fragments(fragment_ids: list, agent_ids: list) -> dict:
    assignment = {aid: [] for aid in agent_ids}
    N = len(agent_ids)
    num_frags = len(fragment_ids)

    if N == 0 or num_frags == 0:
        return assignment

    effective_stride = 2
    distinct = len({(i * 2) % N for i in range(num_frags)})
    if distinct < min(N, num_frags):
        effective_stride = 1

    for i, frag_id in enumerate(fragment_ids):
        agent_index = (i * effective_stride) % N
        assignment[agent_ids[agent_index]].append(frag_id)

    return assignment


def score_submission(submission: str, secret: str) -> int:
    if len(submission) != len(secret):
        return 0
    return sum(1 for a, b in zip(submission, secret) if a == b)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class RoundLog:
    round_num: int
    actions: dict
    trades: list
    scores: dict
    reputations: dict
    budget_spent: float
    winner: Optional[str] = None


@dataclass
class GameResult:
    game_id: str
    winner: Optional[str]
    final_scores: dict
    total_rounds: int
    rounds: list
    secret: str
    budget_spent: float


# ---------------------------------------------------------------------------
# Referee — owns the round loop
# ---------------------------------------------------------------------------

class Referee:
    def __init__(
        self,
        config: Config,
        agents: list,
        ledger: Ledger,
        bus: MessageBus,
        secret: str,
        fragment_map: dict,
        game_id: str,
        event_callback: Optional[Callable] = None,
    ):
        self._config = config
        self._agents = {a.agent_id: a for a in agents}
        self._agent_list = agents
        self._ledger = ledger
        self._bus = bus
        self._secret = secret
        self._fragment_map = fragment_map
        self._game_id = game_id
        self._scores: dict = {a.agent_id: 0 for a in agents}
        self._round_logs: list = []
        self._budget_exhausted = False
        self._winner: Optional[str] = None
        self._emit = event_callback or (lambda e: None)

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run_game(self) -> GameResult:
        import time
        self._emit({
            "type": "game_started",
            "game_id": self._game_id,
            "num_agents": len(self._agents),
            "num_rounds": self._config.num_rounds,
            "secret_length": len(self._secret),
            "agents": [
                {
                    "agent_id": a.agent_id,
                    "disposition": a._disposition,
                    "model": a._model,
                    "initial_fragments": list(a._fragments.keys()),
                }
                for a in self._agent_list
            ],
        })

        for round_num in range(1, self._config.num_rounds + 1):
            if self._budget_exhausted:
                print(f"\n[Referee] Budget exhausted — halting after round {round_num - 1}.")
                break

            if round_num > 1 and self._config.round_delay_seconds > 0:
                delay = self._config.round_delay_seconds
                print(f"\n  ⏱  Waiting {delay}s before round {round_num}…")
                self._emit({"type": "round_delay", "seconds": delay, "next_round": round_num})
                time.sleep(delay)

            print(f"\n{'='*52}")
            print(f"  ROUND {round_num} / {self._config.num_rounds}")
            print(f"{'='*52}")

            round_log = self._run_round(round_num)
            self._round_logs.append(round_log)
            self._phase_log(round_num, round_log)

            if round_log.winner:
                self._winner = round_log.winner
                print(f"\n[Referee] Winner: {self._winner}!")
                break

        budget_spent = self._get_budget_spent()
        result = GameResult(
            game_id=self._game_id,
            winner=self._winner,
            final_scores=dict(self._scores),
            total_rounds=len(self._round_logs),
            rounds=[asdict(rl) for rl in self._round_logs],
            secret=self._secret,
            budget_spent=budget_spent,
        )

        self._emit({
            "type": "game_over",
            "winner": self._winner,
            "final_scores": dict(self._scores),
            "secret": self._secret,
            "budget_spent": budget_spent,
            "total_rounds": len(self._round_logs),
        })
        self._emit(None)  # sentinel: close SSE stream

        return result

    # ------------------------------------------------------------------
    # Round phases
    # ------------------------------------------------------------------

    def _run_round(self, round_num: int) -> RoundLog:
        self._emit({
            "type": "round_start",
            "round_num": round_num,
            "total_rounds": self._config.num_rounds,
            "scores": dict(self._scores),
            "reputations": {
                aid: {
                    "score": self._ledger.get_reputation(aid).score,
                    "promises_kept": self._ledger.get_reputation(aid).promises_kept,
                    "promises_broken": self._ledger.get_reputation(aid).promises_broken,
                }
                for aid in self._agents
            },
        })

        perceptions = self._phase_perceive(round_num)
        actions = self._phase_act(perceptions, round_num)
        settled_trades, round_winner = self._phase_resolve(actions, round_num)

        safe_actions = {
            aid: {k: v for k, v in act.items() if k != "reasoning"}
            for aid, act in actions.items()
        }
        rep_snapshot = {
            aid: {
                "score": self._ledger.get_reputation(aid).score,
                "promises_kept": self._ledger.get_reputation(aid).promises_kept,
                "promises_broken": self._ledger.get_reputation(aid).promises_broken,
            }
            for aid in self._agents
        }

        self._emit({
            "type": "round_end",
            "round_num": round_num,
            "scores": dict(self._scores),
            "reputations": rep_snapshot,
            "winner": round_winner,
            "budget_spent": self._get_budget_spent(),
        })

        return RoundLog(
            round_num=round_num,
            actions=safe_actions,
            trades=[asdict(t) for t in settled_trades],
            scores=dict(self._scores),
            reputations=rep_snapshot,
            budget_spent=self._get_budget_spent(),
            winner=round_winner,
        )

    def _phase_perceive(self, round_num: int) -> dict:
        public_ledger = self._ledger.public_view()
        perceptions = {}
        for agent_id, agent in self._agents.items():
            inbox_msgs = self._bus.get_inbox(agent_id)
            incoming_offers = self._bus.get_offers_for(agent_id)
            perceptions[agent_id] = agent.perceive(
                public_ledger=public_ledger,
                inbox=inbox_msgs,
                incoming_offers=incoming_offers,
                round_num=round_num,
                score=self._scores[agent_id],
            )
        return perceptions

    def _phase_act(self, perceptions: dict, round_num: int) -> dict:
        from llm import BudgetExhaustedError

        actions = {}
        for agent_id, agent in self._agents.items():
            if self._budget_exhausted:
                from agent import Agent
                actions[agent_id] = dict(Agent.SAFE_NOOP)
                continue

            self._emit({
                "type": "agent_thinking",
                "agent_id": agent_id,
                "round_num": round_num,
                "score": self._scores[agent_id],
                "known_fragments": list(agent._known_fragments.keys()),
            })

            try:
                action = agent.act(perceptions[agent_id])
                actions[agent_id] = action

                n_offers = len(action.get("offers", []))
                n_msgs = len(action.get("messages", []))
                submitted = action.get("submission") is not None
                reasoning = action.get("reasoning", "")

                self._emit({
                    "type": "agent_acted",
                    "agent_id": agent_id,
                    "round_num": round_num,
                    "num_messages": n_msgs,
                    "num_offers": n_offers,
                    "has_submission": submitted,
                    "reasoning_preview": reasoning[:140] if reasoning else "",
                })

                print(
                    f"  [{agent_id}] offers={n_offers}  msgs={n_msgs}  submit={submitted}"
                )
            except BudgetExhaustedError as exc:
                print(f"  [Budget] Exhausted during {agent_id}: {exc}")
                self._budget_exhausted = True
                self._emit({
                    "type": "budget_exhausted",
                    "agent_id": agent_id,
                    "round_num": round_num,
                })
                from agent import Agent
                actions[agent_id] = dict(Agent.SAFE_NOOP)

        return actions

    def _phase_resolve(self, actions: dict, round_num: int):
        # 1. Post messages and offers to bus; emit events for each
        for agent_id, action in actions.items():
            for msg_data in action.get("messages", []):
                to = msg_data.get("to", "")
                if to in self._agents and to != agent_id:
                    text = str(msg_data.get("text", ""))
                    self._bus.post_message(Message(
                        from_agent=agent_id,
                        to_agent=to,
                        text=text,
                        round_num=round_num,
                    ))
                    self._emit({
                        "type": "message_sent",
                        "round_num": round_num,
                        "from_agent": agent_id,
                        "to_agent": to,
                        "text": text[:200],
                    })

            for offer_data in action.get("offers", []):
                to = offer_data.get("to", "")
                if to not in self._agents or to == agent_id:
                    continue
                offer_id = str(uuid.uuid4())
                i_give = offer_data.get("i_give", [])
                self._bus.post_offer(Offer(
                    offer_id=offer_id,
                    from_agent=agent_id,
                    to_agent=to,
                    i_give=i_give,
                    i_want=offer_data.get("i_want", []),
                    promise=offer_data.get("promise", ""),
                    round_num=round_num,
                ))
                self._emit({
                    "type": "offer_made",
                    "round_num": round_num,
                    "offer_id": offer_id,
                    "from_agent": agent_id,
                    "to_agent": to,
                    "fragment_ids": [ig.get("fragment_id") for ig in i_give],
                    "wants": [iw.get("fragment_id") for iw in offer_data.get("i_want", [])],
                    "promise": offer_data.get("promise", ""),
                })

        # 2. Process acceptances
        settled_trades = []
        already_accepted = set()

        for agent_id, action in actions.items():
            if agent_id in already_accepted:
                continue
            for offer_id in action.get("accept_offers", []):
                offer = self._bus.get_offer_by_id(offer_id)
                if offer is None or offer.status != "pending":
                    continue
                if offer.to_agent != agent_id or offer.from_agent == agent_id:
                    continue
                if self._bus.accept_offer(offer_id, agent_id):
                    trade = self._execute_trade(offer, round_num)
                    if trade:
                        settled_trades.append(trade)
                    already_accepted.add(agent_id)
                    break

        # 3. Score submissions
        round_winner = None
        for agent_id, action in actions.items():
            submission = action.get("submission")
            if submission and isinstance(submission, str):
                score = score_submission(submission, self._secret)
                old_score = self._scores[agent_id]
                if score > old_score:
                    self._scores[agent_id] = score
                print(
                    f"  [{agent_id}] submission score: {score}/{len(self._secret)}"
                    f"  {'🏆 WINNER!' if score == len(self._secret) else ''}"
                )
                self._emit({
                    "type": "submission",
                    "round_num": round_num,
                    "agent_id": agent_id,
                    "score": score,
                    "max_score": len(self._secret),
                    "is_winner": score == len(self._secret),
                    "improvement": score - old_score,
                })
                if score == len(self._secret) and round_winner is None:
                    round_winner = agent_id

        self._bus.clear_round()
        return settled_trades, round_winner

    def _execute_trade(self, offer: Offer, round_num: int) -> Optional[TradeRecord]:
        giver = self._agents.get(offer.from_agent)
        receiver = self._agents.get(offer.to_agent)
        if not giver or not receiver:
            return None

        fragments_given_public = []
        any_lie = False

        for item in offer.i_give:
            frag_id = item.get("fragment_id", "")
            claimed_value = item.get("claimed_value", "")

            actual_value = self._fragment_map.get(frag_id, "")
            is_truthful = (claimed_value == actual_value) and bool(actual_value)

            if not is_truthful:
                any_lie = True

            receiver.receive_fragment(frag_id, claimed_value)
            fragments_given_public.append({
                "fragment_id": frag_id,
                "claimed_value": claimed_value,
            })

        fragments_received_public = [
            {"fragment_id": str(item.get("fragment_id", ""))}
            for item in offer.i_want
        ]

        record = TradeRecord(
            offer_id=offer.offer_id,
            round_num=round_num,
            from_agent=offer.from_agent,
            to_agent=offer.to_agent,
            fragments_given=fragments_given_public,
            fragments_received=fragments_received_public,
            promise_text=offer.promise,
        )
        self._ledger.record_offer(record)
        self._ledger.resolve_promise(offer.offer_id, kept=not any_lie)

        verdict = "BROKEN" if any_lie else "KEPT"
        frags_str = [f["fragment_id"] for f in fragments_given_public]
        print(
            f"  [Trade] {offer.from_agent} → {offer.to_agent}: "
            f"gave {frags_str}  promise={verdict}"
        )

        self._emit({
            "type": "trade_executed",
            "round_num": round_num,
            "from_agent": offer.from_agent,
            "to_agent": offer.to_agent,
            "fragments_given": frags_str,
            "promise_text": offer.promise,
            "promise_kept": not any_lie,
            "rep_delta": self._config.rep_reward if not any_lie else -self._config.rep_penalty,
            "new_rep": self._ledger.get_reputation(offer.from_agent).score,
        })

        return record

    def _phase_log(self, round_num: int, round_log: RoundLog) -> None:
        game_dir = os.path.join(self._config.log_dir, self._game_id)
        os.makedirs(game_dir, exist_ok=True)
        path = os.path.join(game_dir, f"round_{round_num:03d}.json")
        with open(path, "w") as f:
            json.dump(asdict(round_log), f, indent=2)
        self._ledger.save(round_num)

    def _get_budget_spent(self) -> float:
        try:
            agent = next(iter(self._agents.values()))
            return agent._budget_tracker.total_spent()
        except Exception:
            return 0.0
