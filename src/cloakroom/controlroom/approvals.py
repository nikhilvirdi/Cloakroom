"""The out-of-band approval channel: the only place an approval decision is created."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hmac import compare_digest

from cloakroom.controlroom.events import EventBus
from cloakroom.controlroom.hooks import CardContext, CardContextSource
from cloakroom.ports import (
    ApprovalChallenge,
    ApprovalDecision,
    HydratedPreview,
    ReversibilityClass,
)

_log = logging.getLogger("cloakroom.controlroom")
APPROVER = "local_user"


@dataclass(slots=True)
class Card:
    """One pending approval as the operator sees it."""

    challenge: ApprovalChallenge
    preview: HydratedPreview
    context: CardContext
    decision: bool | None = None
    signal: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    @property
    def entry_id(self) -> str:
        return self.challenge.call.entry_id

    @property
    def payload_hash(self) -> str:
        return self.challenge.call.hydrated_payload_hash


class ControlRoomApprovals:
    """Implements the pipeline's ``ApprovalResolver`` and the operator's decision calls.

    A decision is only ever built here from the card the operator was shown: the hash the
    browser echoes must equal the hash of that card, and the resulting ``ApprovalDecision``
    carries the card's hash, so a different payload can never ride on the same click.
    """

    def __init__(self, bus: EventBus, context: CardContextSource | None = None) -> None:
        self._bus = bus
        self._context = context
        self._cards: dict[str, Card] = {}

    # -- the pipeline side (ApprovalResolver) ---------------------------------------------------

    async def await_decision(
        self, challenge: ApprovalChallenge, preview: HydratedPreview, wait_seconds: float
    ) -> ApprovalDecision | None:
        entry_id = challenge.call.entry_id
        card = self._cards.get(entry_id)
        if card is None:
            context = CardContext()
            if self._context is not None:
                with suppress(Exception):  # missing context degrades the card, never blocks it
                    context = self._context.context_for(challenge)
            card = self._cards[entry_id] = Card(challenge, preview, context)
            self._bus.publish("approval", id=entry_id, state="pending")
        if card.decision is None:
            with suppress(TimeoutError):
                await asyncio.wait_for(card.signal.wait(), wait_seconds)
        if card.decision is None:
            return None
        return ApprovalDecision(entry_id, card.payload_hash, APPROVER, card.decision)

    # -- the operator side ----------------------------------------------------------------------

    def pending(self) -> list[Card]:
        """Cards still awaiting a decision, oldest first; expired ones are dropped."""
        now = datetime.now(UTC)
        for entry_id in [e for e, c in self._cards.items() if c.challenge.is_expired(now)]:
            del self._cards[entry_id]
        return [card for card in self._cards.values() if card.decision is None]

    def get(self, entry_id: str) -> Card | None:
        return next((card for card in self.pending() if card.entry_id == entry_id), None)

    def decide(self, entry_id: str, approved: bool, presented_hash: object) -> bool:
        """Record the operator's choice for the card they were shown."""
        card = self.get(entry_id)
        if (
            card is None
            or type(approved) is not bool
            or type(presented_hash) is not str
            or not compare_digest(presented_hash, card.payload_hash)
        ):
            return False
        card.decision = approved
        card.signal.set()
        _log.info("approval %s by operator: %s", "granted" if approved else "denied", entry_id)
        self._bus.publish("approval", id=entry_id, state="decided")
        return True

    def decide_batch(
        self, entry_ids: list[str], approved: bool, hashes: dict[str, str]
    ) -> dict[str, bool]:
        """Decide several untrusted R2 writes at once, all or nothing.

        Only local reversible writes may be batched; anything else, an unknown id, or a hash
        that does not match its card rejects the whole batch.
        """
        cards = [self.get(entry_id) for entry_id in entry_ids]
        if (
            not entry_ids
            or len(set(entry_ids)) != len(entry_ids)
            or any(card is None for card in cards)
            or any(
                card is not None
                and card.challenge.call.request.reversibility_class is not ReversibilityClass.R2
                for card in cards
            )
        ):
            return dict.fromkeys(entry_ids, False)
        if any(
            type(hashes.get(entry_id)) is not str
            or not compare_digest(hashes[entry_id], card.payload_hash)
            for entry_id, card in zip(entry_ids, cards, strict=True)
            if card is not None
        ):
            return dict.fromkeys(entry_ids, False)
        return {
            entry_id: self.decide(entry_id, approved, hashes[entry_id]) for entry_id in entry_ids
        }
