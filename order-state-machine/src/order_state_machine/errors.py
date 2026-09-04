"""Domain and application errors used by the order service."""

from __future__ import annotations

from uuid import UUID

from .domain import OrderState


class OrderStateMachineError(Exception):
    """Base error for expected order state machine failures."""


class OrderNotFound(OrderStateMachineError):
    """Raised when an order ID does not exist."""

    def __init__(self, order_id: UUID) -> None:
        self.order_id = order_id
        super().__init__(f"Order {order_id} was not found")


class InvalidTransition(OrderStateMachineError):
    """Raised when a requested state transition is not allowed."""

    def __init__(self, from_state: OrderState, to_state: OrderState) -> None:
        self.from_state = from_state
        self.to_state = to_state
        super().__init__(
            f"Cannot transition order from {from_state.value} to {to_state.value}"
        )


class PaymentDeclined(OrderStateMachineError):
    """Raised by a payment gateway when authorization is declined."""


class CompletionFailed(OrderStateMachineError):
    """Raised when the downstream completion operation fails."""


class PaymentVoidFailed(OrderStateMachineError):
    """Raised when a previously authorized payment cannot be voided."""


class PartialFailureError(OrderStateMachineError):
    """Raised after a partial failure is persisted for manual resolution."""

    def __init__(
        self,
        order_id: UUID,
        completion_error: CompletionFailed,
        void_error: PaymentVoidFailed,
    ) -> None:
        self.order_id = order_id
        self.completion_error = completion_error
        self.void_error = void_error
        super().__init__(
            "Order completion failed and the authorized payment could not be voided; "
            f"order {order_id} requires manual attention"
        )
