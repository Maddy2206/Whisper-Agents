"""
Deterministic core tests — zero LLM calls required.

Run: python -m pytest tests/ -v
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from referee import (
    generate_secret,
    generate_fragments,
    get_fragment_positions,
    distribute_fragments,
    score_submission,
)
from ledger import Ledger, TradeRecord
from bus import MessageBus, Message, Offer
from config import Config


# ===========================================================================
# Scoring
# ===========================================================================

def test_score_perfect():
    assert score_submission("abcdefghijkl", "abcdefghijkl") == 12

def test_score_zero():
    assert score_submission("XXXXXXXXXXXX", "abcdefghijkl") == 0

def test_score_partial():
    assert score_submission("abcXXXXXXXXX", "abcdefghijkl") == 3

def test_score_wrong_length_short():
    assert score_submission("abc", "abcdefghijkl") == 0

def test_score_wrong_length_long():
    assert score_submission("abcdefghijklMN", "abcdefghijkl") == 0

def test_score_one_off():
    assert score_submission("abcdefghijkX", "abcdefghijkl") == 11

def test_score_all_correct_except_one():
    secret = "HelloWorld12"
    guess  = "HelloWorld1X"
    assert score_submission(guess, secret) == 11


# ===========================================================================
# Fragment generation
# ===========================================================================

def test_fragment_slices():
    secret = "abcdefghijkl"
    frags = generate_fragments(secret, frag_len=3, stride=3)
    assert frags["F1"] == "abc"
    assert frags["F2"] == "def"
    assert frags["F3"] == "ghi"
    assert frags["F4"] == "jkl"
    assert "F5" not in frags  # non-overlapping = exactly 4 fragments

def test_fragment_count_default():
    frags = generate_fragments("abcdefghijkl", frag_len=3, stride=3)
    assert len(frags) == 4

def test_fragments_cover_full_secret():
    secret = "abcdefghijkl"
    positions = get_fragment_positions(len(secret), frag_len=3, stride=3)
    covered = set()
    for fid, (start, end) in positions.items():
        covered.update(range(start, end))
    assert covered == set(range(12))

def test_fragments_values_match_secret():
    secret = "ABCDEFGHIJKL"
    frags = generate_fragments(secret, frag_len=3, stride=2)
    positions = get_fragment_positions(len(secret), frag_len=3, stride=2)
    for fid, val in frags.items():
        start, end = positions[fid]
        assert secret[start:end] == val, f"{fid} mismatch: {val!r} != {secret[start:end]!r}"

def test_generate_secret_length():
    for n in [8, 12, 16]:
        s = generate_secret(n)
        assert len(s) == n

def test_generate_secret_alphanumeric():
    import string
    valid = set(string.ascii_letters + string.digits)
    s = generate_secret(50)
    assert all(c in valid for c in s)


# ===========================================================================
# Fragment distribution
# ===========================================================================

def _coverage(frag_ids: list, positions: dict) -> set:
    covered = set()
    for fid in frag_ids:
        if fid in positions:
            s, e = positions[fid]
            covered.update(range(s, e))
    return covered

def test_distribution_all_frags_assigned():
    fids = ["F1", "F2", "F3", "F4"]
    aids = ["A", "B", "C"]
    dist = distribute_fragments(fids, aids)
    all_assigned = []
    for frags in dist.values():
        all_assigned.extend(frags)
    assert sorted(all_assigned) == sorted(fids)

def test_distribution_n3_no_agent_has_all():
    fids = ["F1", "F2", "F3", "F4"]
    aids = ["A", "B", "C"]
    dist = distribute_fragments(fids, aids)
    positions = get_fragment_positions(12, 3, 3)
    for agent, frags in dist.items():
        cov = _coverage(frags, positions)
        assert len(cov) < 12, f"{agent} can reconstruct alone!"

def test_distribution_n3_union_covers_all():
    fids = ["F1", "F2", "F3", "F4"]
    aids = ["A", "B", "C"]
    dist = distribute_fragments(fids, aids)
    positions = get_fragment_positions(12, 3, 3)
    union = set()
    for frags in dist.values():
        union |= _coverage(frags, positions)
    assert union == set(range(12))

def test_distribution_n4_one_each():
    fids = ["F1", "F2", "F3", "F4"]
    aids = ["A", "B", "C", "D"]
    dist = distribute_fragments(fids, aids)
    for agent, frags in dist.items():
        assert len(frags) <= 1, f"{agent} got {len(frags)} frags"

def test_distribution_n3_each_agent_gets_some():
    fids = ["F1", "F2", "F3", "F4"]
    aids = ["A", "B", "C"]
    dist = distribute_fragments(fids, aids)
    for agent, frags in dist.items():
        assert len(frags) > 0, f"{agent} got no fragments"

def test_distribution_empty_agents():
    dist = distribute_fragments(["F1", "F2"], [])
    assert dist == {}

def test_distribution_empty_frags():
    aids = ["A", "B", "C"]
    dist = distribute_fragments([], aids)
    assert all(v == [] for v in dist.values())


# ===========================================================================
# Ledger
# ===========================================================================

def test_reputation_reward():
    ledger = Ledger(log_dir="/tmp/whisper_test", game_id="t1", rep_reward=1, rep_penalty=2)
    ledger.update_reputation("A", 1)
    assert ledger.get_reputation("A").score == 1
    assert ledger.get_reputation("A").promises_kept == 1
    assert ledger.get_reputation("A").promises_broken == 0

def test_reputation_penalty():
    ledger = Ledger(log_dir="/tmp/whisper_test", game_id="t2", rep_reward=1, rep_penalty=2)
    ledger.update_reputation("A", -2)
    assert ledger.get_reputation("A").score == -2
    assert ledger.get_reputation("A").promises_broken == 1

def test_reputation_cumulative():
    ledger = Ledger(log_dir="/tmp/whisper_test", game_id="t3", rep_reward=1, rep_penalty=2)
    ledger.update_reputation("A", 1)
    ledger.update_reputation("A", 1)
    ledger.update_reputation("A", -2)
    assert ledger.get_reputation("A").score == 0
    assert ledger.get_reputation("A").promises_kept == 2
    assert ledger.get_reputation("A").promises_broken == 1

def test_resolve_promise_kept():
    ledger = Ledger(log_dir="/tmp/whisper_test", game_id="t4", rep_reward=1, rep_penalty=2)
    record = TradeRecord(
        offer_id="o1", round_num=1,
        from_agent="A", to_agent="B",
        fragments_given=[{"fragment_id": "F1", "claimed_value": "abc"}],
        fragments_received=[],
        promise_text="I'll share F2 next round",
    )
    ledger.record_offer(record)
    ledger.resolve_promise("o1", kept=True)
    assert ledger.get_reputation("A").score == 1
    assert ledger.get_reputation("A").promises_kept == 1

def test_resolve_promise_broken():
    ledger = Ledger(log_dir="/tmp/whisper_test", game_id="t5", rep_reward=1, rep_penalty=2)
    record = TradeRecord(
        offer_id="o2", round_num=1,
        from_agent="X", to_agent="Y",
        fragments_given=[],
        fragments_received=[],
        promise_text="",
    )
    ledger.record_offer(record)
    ledger.resolve_promise("o2", kept=False)
    assert ledger.get_reputation("X").score == -2
    assert ledger.get_reputation("X").promises_broken == 1

def test_public_view_structure():
    ledger = Ledger(log_dir="/tmp/whisper_test", game_id="t6")
    ledger.update_reputation("A", 1)
    view = ledger.public_view()
    assert "reputations" in view
    assert "recent_trades" in view
    assert "A" in view["reputations"]

def test_public_view_hides_is_truthful():
    ledger = Ledger(log_dir="/tmp/whisper_test", game_id="t7")
    record = TradeRecord(
        offer_id="o3", round_num=1,
        from_agent="A", to_agent="B",
        fragments_given=[{"fragment_id": "F1", "claimed_value": "xyz"}],
        fragments_received=[],
        promise_text="",
    )
    ledger.record_offer(record)
    view = ledger.public_view()
    for trade in view["recent_trades"]:
        assert "is_truthful" not in trade
        # Confirm the traded fragment info is not in the public trade view at all
        assert "fragments_given" not in trade

def test_public_view_max_20_trades():
    ledger = Ledger(log_dir="/tmp/whisper_test", game_id="t8")
    for i in range(25):
        record = TradeRecord(
            offer_id=f"o{i}", round_num=1,
            from_agent="A", to_agent="B",
            fragments_given=[], fragments_received=[],
            promise_text="",
        )
        ledger.record_offer(record)
    view = ledger.public_view()
    assert len(view["recent_trades"]) <= 20


# ===========================================================================
# MessageBus
# ===========================================================================

def _make_offer(offer_id, from_agent, to_agent):
    return Offer(
        offer_id=offer_id,
        from_agent=from_agent,
        to_agent=to_agent,
        i_give=[],
        i_want=[],
        promise="",
        round_num=1,
    )

def test_self_offer_dropped():
    bus = MessageBus()
    bus.post_offer(_make_offer("x", "A", "A"))
    assert bus.get_offers_for("A") == []
    assert bus.get_offer_by_id("x") is None

def test_self_message_dropped():
    bus = MessageBus()
    bus.post_message(Message(from_agent="A", to_agent="A", text="hi", round_num=1))
    assert bus.get_inbox("A") == []

def test_message_routing():
    bus = MessageBus()
    bus.post_message(Message(from_agent="A", to_agent="B", text="hello", round_num=1))
    assert len(bus.get_inbox("B")) == 1
    assert bus.get_inbox("A") == []
    assert bus.get_inbox("C") == []

def test_accept_wrong_agent_rejected():
    bus = MessageBus()
    bus.post_offer(_make_offer("x", "A", "B"))
    assert bus.accept_offer("x", "C") is False
    assert bus.get_offer_by_id("x").status == "pending"

def test_accept_own_offer_rejected():
    bus = MessageBus()
    bus.post_offer(_make_offer("y", "A", "B"))
    assert bus.accept_offer("y", "A") is False

def test_accept_valid_offer():
    bus = MessageBus()
    bus.post_offer(_make_offer("z", "A", "B"))
    assert bus.accept_offer("z", "B") is True
    assert bus.get_offer_by_id("z").status == "accepted"

def test_double_accept_rejected():
    bus = MessageBus()
    bus.post_offer(_make_offer("d", "A", "B"))
    bus.accept_offer("d", "B")
    assert bus.accept_offer("d", "B") is False

def test_offers_survive_one_clear_then_expire():
    """Offers survive the first clear (so agents see them next round) and expire after the second."""
    bus = MessageBus()
    bus.post_offer(_make_offer("e", "A", "B"))

    # After first clear: still visible so agents can accept next round
    bus.clear_round()
    offer = bus.get_offer_by_id("e")
    assert offer.status == "pending", "Offer should survive first clear"
    assert len(bus.get_offers_for("B")) == 1

    # After second clear (not accepted): now expires
    bus.clear_round()
    offer = bus.get_offer_by_id("e")
    assert offer.status == "expired"
    assert bus.get_offers_for("B") == []

def test_messages_clear_after_round():
    bus = MessageBus()
    bus.post_message(Message(from_agent="A", to_agent="B", text="hi", round_num=1))
    bus.clear_round()
    assert bus.get_inbox("B") == []

def test_nonexistent_offer_accept():
    bus = MessageBus()
    assert bus.accept_offer("nonexistent", "B") is False


# ===========================================================================
# Config
# ===========================================================================

def test_config_defaults():
    c = Config()
    assert c.num_agents == 3
    assert c.num_rounds == 5
    assert c.code_length == 12

def test_config_too_few_agents():
    with pytest.raises(ValueError):
        Config(num_agents=2)

def test_config_model_for():
    c = Config(model_assignment={"Agent_0": "qwen-max"})
    assert c.model_for("Agent_0") == "qwen-max"
    assert c.model_for("Agent_1") == c.default_model
