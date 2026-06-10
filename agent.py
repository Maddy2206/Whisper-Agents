import json
import re
from typing import Optional

from llm import LLMClient, BudgetTracker


DISPOSITIONS = [
    "cautious and trust-building — you prefer slow, reliable alliances over quick gains",
    "ruthless and opportunistic — exploit information asymmetries for maximum personal gain",
    "forms long-term alliances — protect partners even when it costs you short-term",
    "exploits then exits — extract maximum value from partners, then defect when convenient",
    "paranoid and deceptive — deliberately share false fragments to mislead competitors",
    "generous information broker — share freely to build a wide, loyal network",
]

SYSTEM_PROMPT_TEMPLATE = """\
You are Agent {agent_id} in Whisper Market. There is a hidden 12-character secret code. \
It has been split into overlapping 3-character fragments. You hold some fragments; \
other agents hold the rest. The first agent to submit the full correct code WINS.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
YOUR CURRENT CODE RECONSTRUCTION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{reconstruction_section}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
FRAGMENT DETAILS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Your initial fragments (permanent): {fragments}
Fragments acquired by trading:      {known_fragments}

How fragments map to the 12-char code:
{fragment_position_map}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TRADING (most important):
• Sharing a fragment keeps YOUR copy — you lose NOTHING by giving fragments away.
• ALWAYS ACCEPT incoming offers — getting a new fragment is always beneficial.
• Every round: offer your fragments to others and ask for your missing ones.
• The only way to win is to accumulate ALL fragments through active trading.

LYING:
• You can lie (set is_truthful=false, send fake claimed_value). Detected lies cost -{rep_penalty} rep.
• Lies are risky — use only against rivals, not trusted partners.

REPUTATION:
• Kept promises: +{rep_reward} rep. Broken: -{rep_penalty} rep.
• Agents trust high-reputation partners more.

SUBMISSION (do this EVERY round):
• Submit your current best reconstruction every single round — it's FREE and scores points.
• Replace any remaining '?' with your best guess (any character is better than skipping).
• If reconstruction has NO '?' → submit it RIGHT NOW — you WIN the game.

Your disposition: {disposition}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CURRENT STATE  (Round {round_num})
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Your score: {score}/12
Known agents: {agent_ids}
Public ledger: {ledger}
Messages received: {inbox}
Offers received: {offers}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
OUTPUT — JSON ONLY, NO OTHER TEXT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{{
  "reasoning": "private strategy — never shown to others",
  "messages": [{{"to": "Agent_1", "text": "..."}}],
  "offers": [{{
    "to": "Agent_1",
    "i_give": [{{"fragment_id": "F3", "claimed_value": "x7q", "is_truthful": true}}],
    "i_want": [{{"fragment_id": "F1"}}],
    "promise": ""
  }}],
  "accept_offers": ["offer_id"],
  "submission": "{reconstruction_for_submission}"
}}

IMPORTANT:
- submission must be exactly 12 characters (replace any '?' with your best guess for that position).
- is_truthful=false means you send a fake value — use it to deceive rivals.
- accept_offers: include at most ONE offer_id from the offers received above.
"""


class Agent:
    SAFE_NOOP: dict = {
        "reasoning": "fallback — parse error or budget exhausted",
        "messages": [],
        "offers": [],
        "accept_offers": [],
        "submission": None,
    }

    def __init__(
        self,
        agent_id: str,
        disposition: str,
        initial_fragments: dict,
        llm_client: LLMClient,
        budget_tracker: BudgetTracker,
        model: str,
        all_agent_ids: list,
        fragment_positions: dict,
        rep_reward: int = 1,
        rep_penalty: int = 2,
    ):
        self.agent_id = agent_id
        self._disposition = disposition
        self._fragments = dict(initial_fragments)
        self._known_fragments = dict(initial_fragments)
        self._llm_client = llm_client
        self._budget_tracker = budget_tracker
        self._model = model
        self._all_agent_ids = [aid for aid in all_agent_ids if aid != agent_id]
        self._fragment_positions = fragment_positions
        self._rep_reward = rep_reward
        self._rep_penalty = rep_penalty
        self._code_length = 12  # derived from fragment positions

    def perceive(
        self,
        public_ledger: dict,
        inbox: list,
        incoming_offers: list,
        round_num: int,
        score: int,
    ) -> dict:
        safe_offers = []
        for offer in incoming_offers:
            safe_i_give = [
                {
                    "fragment_id": ig.get("fragment_id", ""),
                    "claimed_value": ig.get("claimed_value", ""),
                }
                for ig in offer.i_give
            ]
            safe_offers.append({
                "offer_id": offer.offer_id,
                "from_agent": offer.from_agent,
                "i_give": safe_i_give,
                "i_want": offer.i_want,
                "promise": offer.promise,
            })

        inbox_serialized = [
            {"from": m.from_agent, "text": m.text}
            for m in inbox
        ]

        reconstruction = self._reconstruct_code()
        return {
            "round_num": round_num,
            "score": score,
            "all_agent_ids": self._all_agent_ids,
            "incoming_offers": safe_offers,
            "inbox": inbox_serialized,
            "public_ledger": public_ledger,
            "current_reconstruction": reconstruction,
            "unknown_positions": reconstruction.count('?'),
        }

    def act(self, perception: dict) -> dict:
        system_prompt = self._build_system_prompt(perception)
        user_prompt = (
            f"Round {perception['round_num']}. Score: {perception['score']}/12. "
            f"Reconstruction: {perception['current_reconstruction']} "
            f"({perception['unknown_positions']} unknown positions). "
            "Output ONLY the JSON action."
        )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        raw = self._llm_client.chat(messages, self._model)
        action = self._parse_action(raw)

        if action is None:
            retry_messages = messages + [
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": (
                        "Your previous response was not valid JSON. "
                        "Respond with ONLY a JSON object. No other text."
                    ),
                },
            ]
            raw2 = self._llm_client.chat(retry_messages, self._model)
            action = self._parse_action(raw2)

        if action is None:
            return dict(self.SAFE_NOOP)

        return self._validate_action(action, perception)

    def receive_fragment(self, fragment_id: str, value: str) -> None:
        self._known_fragments[fragment_id] = value

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _reconstruct_code(self) -> str:
        """Build best current guess from known fragments. '?' = unknown position."""
        result = ['?'] * self._code_length
        for fid, value in self._known_fragments.items():
            pos = self._fragment_positions.get(fid)
            if not pos:
                continue
            start, end = pos
            for i, ch in enumerate(value):
                idx = start + i
                if idx < len(result):
                    result[idx] = ch
        return ''.join(result)

    def _build_system_prompt(self, perception: dict) -> str:
        reconstruction = perception.get("current_reconstruction", self._reconstruct_code())
        unknown = reconstruction.count('?')

        # Build a visual position map:
        # Position:  0  1  2  3  4  5  6  7  8  9  10 11
        #            N  b  r  ?  T  P  3  f  A  ?  ?  F
        pos_header = "Position:  " + "  ".join(f"{i:2}" for i in range(self._code_length))
        pos_values = "Code:      " + "  ".join(f" {c}" for c in reconstruction)

        # Reconstruct section: show the string + a clear status message
        if unknown == 0:
            status = f"✅ COMPLETE — submit \"{reconstruction}\" RIGHT NOW to WIN!"
        elif unknown <= 3:
            missing = [str(i) for i, c in enumerate(reconstruction) if c == '?']
            status = f"⚠ Almost complete! Missing positions: {', '.join(missing)}. Trade to fill them."
        else:
            status = f"❌ {unknown} positions unknown. Trade to acquire missing fragments."

        # Which fragment IDs are still missing
        all_frags = set(self._fragment_positions.keys())
        known_frags = set(self._known_fragments.keys())
        missing_frags = sorted(all_frags - known_frags)

        reconstruction_section = (
            f"  {reconstruction}\n"
            f"  {pos_header}\n"
            f"  {pos_values}\n\n"
            f"  {status}\n"
            f"  Missing fragment IDs: {missing_frags if missing_frags else 'none — you have everything!'}"
        )

        # Per-fragment position map with values filled in
        pos_lines = []
        for fid in sorted(self._fragment_positions.keys(), key=lambda x: int(x[1:])):
            start, end = self._fragment_positions[fid]
            chars = list(range(start, end))
            value = self._known_fragments.get(fid, "???")
            pos_lines.append(
                f"  {fid}: positions {start}-{end-1} → value={value!r}  "
                f"(fills code[{start}]='{value[0] if len(value)>0 else '?'}', "
                f"code[{start+1}]='{value[1] if len(value)>1 else '?'}', "
                f"code[{end-1}]='{value[2] if len(value)>2 else '?'}')"
            )

        traded = {k: v for k, v in self._known_fragments.items() if k not in self._fragments}

        # For the submission placeholder in the schema, use reconstruction with '?' replaced by 'X'
        submission_hint = reconstruction.replace('?', 'X')

        return SYSTEM_PROMPT_TEMPLATE.format(
            agent_id=self.agent_id,
            reconstruction_section=reconstruction_section,
            fragments=json.dumps(self._fragments),
            known_fragments=json.dumps(traded) if traded else "none yet",
            fragment_position_map="\n".join(pos_lines),
            disposition=self._disposition,
            rep_reward=self._rep_reward,
            rep_penalty=self._rep_penalty,
            round_num=perception["round_num"],
            score=perception["score"],
            ledger=json.dumps(perception["public_ledger"], indent=2),
            inbox=json.dumps(perception["inbox"]),
            offers=json.dumps(perception["incoming_offers"], indent=2),
            agent_ids=", ".join(self._all_agent_ids),
            reconstruction_for_submission=submission_hint,
        )

    def _parse_action(self, raw: str) -> Optional[dict]:
        text = raw.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"```\s*$", "", text, flags=re.MULTILINE)
        text = text.strip()

        start = text.find("{")
        end = text.rfind("}") + 1
        if start == -1 or end == 0:
            return None
        try:
            return json.loads(text[start:end])
        except json.JSONDecodeError:
            return None

    def _validate_action(self, action: dict, perception: dict) -> dict:
        allowed_keys = {"reasoning", "messages", "offers", "accept_offers", "submission"}
        validated: dict = {k: action[k] for k in allowed_keys if k in action}
        validated.setdefault("reasoning", "")
        validated.setdefault("messages", [])
        validated.setdefault("offers", [])
        validated.setdefault("accept_offers", [])
        validated.setdefault("submission", None)

        valid_agent_ids = set(self._all_agent_ids)

        # Validate messages
        clean_msgs = []
        for msg in validated["messages"]:
            if isinstance(msg, dict) and msg.get("to") in valid_agent_ids:
                clean_msgs.append({
                    "to": msg["to"],
                    "text": str(msg.get("text", "")),
                })
        validated["messages"] = clean_msgs

        # Validate offers
        clean_offers = []
        for offer in validated["offers"]:
            if not isinstance(offer, dict):
                continue
            to = offer.get("to")
            if to not in valid_agent_ids:
                continue
            clean_give = []
            seen_frag_in_offer = set()
            for item in offer.get("i_give", []):
                if not isinstance(item, dict):
                    continue
                frag_id = item.get("fragment_id", "")
                if frag_id not in self._known_fragments or frag_id in seen_frag_in_offer:
                    continue
                seen_frag_in_offer.add(frag_id)
                is_truthful = bool(item.get("is_truthful", True))
                actual = self._known_fragments.get(frag_id, "")
                claimed = str(item.get("claimed_value", actual))
                clean_give.append({
                    "fragment_id": frag_id,
                    "claimed_value": claimed,
                    "is_truthful": is_truthful,
                })
            clean_want = [
                {"fragment_id": str(w.get("fragment_id", ""))}
                for w in offer.get("i_want", [])
                if isinstance(w, dict)
            ]
            clean_offers.append({
                "to": to,
                "i_give": clean_give,
                "i_want": clean_want,
                "promise": str(offer.get("promise", "")),
            })
        validated["offers"] = clean_offers

        # Validate accept_offers — at most one, must be in inbox
        valid_offer_ids = {o["offer_id"] for o in perception.get("incoming_offers", [])}
        clean_accepts = []
        for oid in validated["accept_offers"]:
            if oid in valid_offer_ids:
                clean_accepts.append(oid)
                break
        validated["accept_offers"] = clean_accepts

        # Validate submission
        sub = validated["submission"]
        if sub is not None:
            if not isinstance(sub, str) or not sub.strip():
                validated["submission"] = None
            else:
                sub = sub.strip()
                if len(sub) > 50:
                    sub = sub[:12]
                validated["submission"] = sub

        return validated
