from dataclasses import dataclass
from typing import Optional


@dataclass
class Message:
    from_agent: str
    to_agent: str
    text: str
    round_num: int


@dataclass
class Offer:
    offer_id: str
    from_agent: str
    to_agent: str
    i_give: list   # [{fragment_id, claimed_value, is_truthful}]
    i_want: list   # [{fragment_id}]
    promise: str
    round_num: int
    status: str = "pending"  # "pending" | "accepted" | "expired"


class MessageBus:
    def __init__(self):
        self._messages: list = []
        self._offers: dict = {}       # offer_id -> Offer
        self._shown_offers: set = set()  # offer_ids that have survived one clear

    def post_message(self, msg: Message) -> None:
        if msg.from_agent == msg.to_agent:
            return
        self._messages.append(msg)

    def post_offer(self, offer: Offer) -> None:
        if offer.from_agent == offer.to_agent:
            return
        self._offers[offer.offer_id] = offer

    def get_inbox(self, agent_id: str) -> list:
        return [m for m in self._messages if m.to_agent == agent_id]

    def get_offers_for(self, agent_id: str) -> list:
        return [
            o for o in self._offers.values()
            if o.to_agent == agent_id and o.status == "pending"
        ]

    def get_offer_by_id(self, offer_id: str) -> Optional[Offer]:
        return self._offers.get(offer_id)

    def accept_offer(self, offer_id: str, accepting_agent: str) -> bool:
        offer = self._offers.get(offer_id)
        if offer is None:
            return False
        if offer.status != "pending":
            return False
        if offer.to_agent != accepting_agent:
            return False
        offer.status = "accepted"
        return True

    def clear_round(self) -> None:
        """
        Offers survive ONE round after posting so agents can see and accept them
        the following turn. The flow is:

          Round N  → offer posted (new, not yet shown)
          Round N  → clear_round: mark as shown (still pending)
          Round N+1 → perceive: offer visible in inbox ✓
          Round N+1 → resolve: acceptance processed ✓
          Round N+1 → clear_round: offer was shown before → expire if still pending

        Messages have a one-round lifetime and are cleared immediately.
        """
        to_expire = []
        for offer_id, offer in self._offers.items():
            if offer.status == "pending":
                if offer_id in self._shown_offers:
                    # Already had one round of visibility — expire now
                    to_expire.append(offer_id)
                else:
                    # First clear: keep alive for next round, mark as shown
                    self._shown_offers.add(offer_id)

        for oid in to_expire:
            self._offers[oid].status = "expired"
            self._shown_offers.discard(oid)

        self._messages.clear()

    def all_offers(self) -> list:
        return list(self._offers.values())
