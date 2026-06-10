"""
Whisper Market — CLI entry point.

Usage examples:
  python main.py                                   # 3 agents, 5 rounds
  python main.py --num-agents 5 --num-rounds 10
  python main.py --replay game_logs/<game_id>      # replay from logs, no LLM calls
  python main.py --model qwen-max --budget 2.0
"""

import argparse
import json
import os
import sys
import uuid

from config import Config
from llm import QwenClient, AnthropicClient, BudgetTracker
from ledger import Ledger
from bus import MessageBus
from referee import (
    generate_secret,
    generate_fragments,
    get_fragment_positions,
    distribute_fragments,
    Referee,
    GameResult,
)
from agent import Agent, DISPOSITIONS
from dashboard import generate_dashboard


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Whisper Market: multi-agent secret code trading simulation"
    )
    p.add_argument("--num-agents", type=int, default=3, help="Number of agents (min 3)")
    p.add_argument("--num-rounds", type=int, default=5, help="Maximum rounds")
    p.add_argument("--model", default="qwen-turbo", help="Default LLM model")
    p.add_argument("--budget", type=float, default=1.0, help="USD budget cap")
    p.add_argument("--log-dir", default="game_logs", help="Directory for round logs")
    p.add_argument("--output-html", default=None, help="Path for dashboard HTML output")
    p.add_argument(
        "--replay",
        default=None,
        metavar="LOG_DIR",
        help="Replay a game from a log directory (no LLM calls)",
    )
    p.add_argument("--seed", type=int, default=None, help="Random seed for reproducibility")
    p.add_argument("--round-delay", type=float, default=3.0,
                   help="Seconds to pause between rounds (default 3.0, set 0 for max speed)")
    return p.parse_args()


def build_llm_client(config: Config, budget: BudgetTracker) -> object:
    qwen_key = os.environ.get("QWEN_API_KEY")
    qwen_url = os.environ.get(
        "QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")

    if qwen_key:
        print(f"  LLM backend: Qwen / DashScope  ({qwen_url})")
        return QwenClient(api_key=qwen_key, base_url=qwen_url, budget_tracker=budget)
    elif anthropic_key:
        print("  LLM backend: Anthropic Claude")
        return AnthropicClient(api_key=anthropic_key, budget_tracker=budget)
    else:
        raise EnvironmentError(
            "\nNo LLM API key found.\n"
            "  For Alibaba Cloud / Qwen:   export QWEN_API_KEY=<your-key>\n"
            "  For Anthropic Claude:       export ANTHROPIC_API_KEY=<your-key>\n"
            "See .env.example for details."
        )


def run_game(config: Config, event_callback=None) -> GameResult:
    game_id = str(uuid.uuid4())[:8]
    secret = generate_secret(config.code_length)
    fragment_map = generate_fragments(secret, config.fragment_length, config.fragment_stride)
    fragment_ids = sorted(fragment_map.keys(), key=lambda x: int(x[1:]))
    frag_positions = get_fragment_positions(
        config.code_length, config.fragment_length, config.fragment_stride
    )

    print(f"\n  Game ID : {game_id}")
    print(f"  Secret  : {secret}  (revealed at game end)")
    print(f"  Frags   : {list(fragment_map.keys())}")

    budget = BudgetTracker(config.budget_usd)
    llm_client = build_llm_client(config, budget)
    ledger = Ledger(config.log_dir, game_id, config.rep_reward, config.rep_penalty)
    bus = MessageBus()

    agent_ids = [f"Agent_{i}" for i in range(config.num_agents)]
    distribution = distribute_fragments(fragment_ids, agent_ids)

    agents = []
    for i, agent_id in enumerate(agent_ids):
        disposition = DISPOSITIONS[i % len(DISPOSITIONS)]
        my_frag_ids = distribution[agent_id]
        my_fragments = {fid: fragment_map[fid] for fid in my_frag_ids}
        agent = Agent(
            agent_id=agent_id,
            disposition=disposition,
            initial_fragments=my_fragments,
            llm_client=llm_client,
            budget_tracker=budget,
            model=config.model_for(agent_id),
            all_agent_ids=agent_ids,
            fragment_positions=frag_positions,
            rep_reward=config.rep_reward,
            rep_penalty=config.rep_penalty,
        )
        agents.append(agent)
        print(f"  {agent_id}: frags={my_frag_ids}  disposition='{disposition[:45]}…'")

    referee = Referee(config, agents, ledger, bus, secret, fragment_map, game_id,
                      event_callback=event_callback)
    return referee.run_game()


def replay_from_log(log_dir: str) -> GameResult:
    """Reconstruct a GameResult from saved round logs. Zero LLM calls."""
    files = sorted(
        [f for f in os.listdir(log_dir) if f.startswith("round_") and f.endswith(".json")],
        key=lambda x: int(x.split("_")[1].split(".")[0]),
    )
    if not files:
        raise ValueError(f"No round_*.json files found in {log_dir}")

    rounds = []
    for fname in files:
        with open(os.path.join(log_dir, fname)) as f:
            rounds.append(json.load(f))

    game_id = os.path.basename(os.path.normpath(log_dir))
    last = rounds[-1]
    return GameResult(
        game_id=game_id,
        winner=last.get("winner"),
        final_scores=last.get("scores", {}),
        total_rounds=len(rounds),
        rounds=rounds,
        secret="[see original game logs]",
        budget_spent=last.get("budget_spent", 0.0),
    )


def print_summary(result: GameResult) -> None:
    print(f"\n{'='*52}")
    print("  GAME OVER")
    print(f"  Winner      : {result.winner or 'No winner this run'}")
    print(f"  Rounds      : {result.total_rounds}")
    print(f"  Budget spent: ${result.budget_spent:.4f}")
    print("  Final scores:")
    for aid, score in sorted(result.final_scores.items(), key=lambda x: -x[1]):
        bar = "█" * score + "░" * (12 - score)
        print(f"    {aid:12s} {score:2d}/12  [{bar}]")
    print(f"{'='*52}")


def main() -> None:
    args = parse_args()

    if args.seed is not None:
        import random
        random.seed(args.seed)

    config = Config(
        num_agents=args.num_agents,
        num_rounds=args.num_rounds,
        default_model=args.model,
        budget_usd=args.budget,
        log_dir=args.log_dir,
        round_delay_seconds=args.round_delay,
    )

    print(f"\n{'='*52}")
    print("  ⬡  WHISPER MARKET")
    print(f"  Agents: {config.num_agents}  |  Rounds: {config.num_rounds}")
    print(f"  Model : {config.default_model}  |  Budget: ${config.budget_usd}")
    print(f"{'='*52}")

    if args.replay:
        print(f"\n[Replay] Reading from: {args.replay}")
        result = replay_from_log(args.replay)
    else:
        result = run_game(config)

    print_summary(result)

    # Generate dashboard
    output_path = args.output_html
    if output_path is None:
        os.makedirs(config.output_dir, exist_ok=True)
        output_path = os.path.join(config.output_dir, f"dashboard_{result.game_id}.html")

    generate_dashboard(result, output_path)
    print(f"\nDashboard → {output_path}")
    print("Open in your browser to explore the trust network.\n")


if __name__ == "__main__":
    main()
