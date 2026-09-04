"""Order aggregate and state transition rules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID


class OrderState(StrEnum):
    """All states supported by the prototype."""

    INITIALIZED = "initialized"
    PAYMENT_AUTHORIZED = "payment_authorized"
    COMPLETE = "complete"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    NEEDS_ATTENTION = "needs_attention"


class OrderAction(StrEnum):
    """Commands accepted by the advance-order API."""

    AUTHORIZE_PAYMENT = "authorize_payment"
    COMPLETE = "complete"


VALID_TRANSITIONS: dict[OrderState, frozenset[OrderState]] = {
    OrderState.INITIALIZED: frozenset(
        {OrderState.PAYMENT_AUTHORIZED, OrderState.REJECTED}
    ),
    OrderState.PAYMENT_AUTHORIZED: frozenset(
        {
            OrderState.COMPLETE,
            OrderState.CANCELLED,
            OrderState.NEEDS_ATTENTION,
        }
    ),
    OrderState.COMPLETE: frozenset(),
    OrderState.REJECTED: frozenset(),
    OrderState.CANCELLED: frozenset(),
    OrderState.NEEDS_ATTENTION: frozenset(),
}


@dataclass(frozen=True, slots=True)
class StateHistoryEntry:
    """An append-only audit record for one state change."""

    from_state: OrderState | None
    to_state: OrderState
    occurred_at: datetime
    reason: str
    details: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Order:
    """Order aggregate that owns and validates state transitions."""

    id: UUID
    amount: Decimal
    currency: str
    state: OrderState
    history: list[StateHistoryEntry]
    payment_authorization_id: str | None = None

    @classmethod
    def create(
        cls,
        order_id: UUID,
        amount: Decimal,
        currency: str,
        occurred_at: datetime,
    ) -> "Order":
        """Create an initialized order with its first history entry."""

        normalized_currency = currency.strip().upper()
        if amount <= 0:
            raise ValueError("Order amount must be greater than zero")
        if len(normalized_currency) != 3 or not normalized_currency.isalpha():
            raise ValueError("Currency must be a three-letter alphabetic code")
        if occurred_at.tzinfo is None:
            raise ValueError("History timestamps must be timezone-aware")

        return cls(
            id=order_id,
            amount=amount,
            currency=normalized_currency,
            state=OrderState.INITIALIZED,
            history=[
                StateHistoryEntry(
                    from_state=None,
                    to_state=OrderState.INITIALIZED,
                    occurred_at=occurred_at,
                    reason="order_created",
                )
            ],
        )

    def transition_to(
        self,
        next_state: OrderState,
        occurred_at: datetime,
        reason: str,
        details: dict[str, str] | None = None,
    ) -> None:
        """Validate and apply a state transition, then append to history."""

        # Local import avoids a domain/errors import cycle at module load time.
        from .errors import InvalidTransition

        if next_state not in VALID_TRANSITIONS[self.state]:
            raise InvalidTransition(self.state, next_state)
        if occurred_at.tzinfo is None:
            raise ValueError("History timestamps must be timezone-aware")

        previous_state = self.state
        self.state = next_state
        self.history.append(
            StateHistoryEntry(
                from_state=previous_state,
                to_state=next_state,
                occurred_at=occurred_at,
                reason=reason,
                details=dict(details or {}),
            )
        )
