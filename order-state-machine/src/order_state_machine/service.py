"""Application service that orchestrates state changes and recovery."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from .domain import Order, OrderAction, OrderState
from .errors import (
    CompletionFailed,
    InvalidTransition,
    OrderNotFound,
    PartialFailureError,
    PaymentDeclined,
    PaymentVoidFailed,
)
from .ports import CompletionGateway, OrderRepository, PaymentGateway

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""

    return datetime.now(timezone.utc)


class OrderService:
    """Coordinates order transitions and stage-specific failure recovery."""

    def __init__(
        self,
        repository: OrderRepository,
        payment_gateway: PaymentGateway,
        completion_gateway: CompletionGateway,
        clock: Clock = utc_now,
    ) -> None:
        self._repository = repository
        self._payment_gateway = payment_gateway
        self._completion_gateway = completion_gateway
        self._clock = clock

    def create_order(self, amount: Decimal, currency: str) -> Order:
        """Create and persist a new initialized order."""

        order = Order.create(
            order_id=uuid4(),
            amount=amount,
            currency=currency,
            occurred_at=self._clock(),
        )
        self._repository.add(order)
        return order

    def get_order(self, order_id: UUID) -> Order:
        """Return an order or raise a typed not-found error."""

        order = self._repository.get(order_id)
        if order is None:
            raise OrderNotFound(order_id)
        return order

    def advance_order(self, order_id: UUID, action: OrderAction) -> Order:
        """Run one allowed command against an order."""

        if action is OrderAction.AUTHORIZE_PAYMENT:
            return self._authorize_payment(order_id)
        if action is OrderAction.COMPLETE:
            return self._complete_order(order_id)
        raise ValueError(f"Unsupported action: {action}")

    def _authorize_payment(self, order_id: UUID) -> Order:
        order = self.get_order(order_id)
        if order.state is not OrderState.INITIALIZED:
            raise InvalidTransition(order.state, OrderState.PAYMENT_AUTHORIZED)

        try:
            authorization_id = self._payment_gateway.authorize(
                order_id=order.id,
                amount=order.amount,
                currency=order.currency,
            )
        except PaymentDeclined as error:
            order.transition_to(
                OrderState.REJECTED,
                occurred_at=self._clock(),
                reason="payment_declined",
                details={"payment_error": str(error)},
            )
            self._repository.save(order)
            return order

        order.payment_authorization_id = authorization_id
        order.transition_to(
            OrderState.PAYMENT_AUTHORIZED,
            occurred_at=self._clock(),
            reason="payment_authorized",
            details={"authorization_id": authorization_id},
        )
        self._repository.save(order)
        return order

    def _complete_order(self, order_id: UUID) -> Order:
        order = self.get_order(order_id)
        if order.state is not OrderState.PAYMENT_AUTHORIZED:
            raise InvalidTransition(order.state, OrderState.COMPLETE)
        if order.payment_authorization_id is None:
            # This protects an invariant even if malformed data enters persistence.
            raise RuntimeError("Authorized order is missing a payment authorization ID")

        try:
            self._completion_gateway.complete(order.id)
        except CompletionFailed as completion_error:
            return self._recover_from_completion_failure(order, completion_error)

        order.transition_to(
            OrderState.COMPLETE,
            occurred_at=self._clock(),
            reason="order_completed",
        )
        self._repository.save(order)
        return order

    def _recover_from_completion_failure(
        self,
        order: Order,
        completion_error: CompletionFailed,
    ) -> Order:
        assert order.payment_authorization_id is not None

        try:
            self._payment_gateway.void(
                order_id=order.id,
                authorization_id=order.payment_authorization_id,
            )
        except PaymentVoidFailed as void_error:
            order.transition_to(
                OrderState.NEEDS_ATTENTION,
                occurred_at=self._clock(),
                reason="completion_failed_and_payment_void_failed",
                details={
                    "completion_error": str(completion_error),
                    "void_error": str(void_error),
                },
            )
            # Persist the partial-failure state before surfacing the error.
            self._repository.save(order)
            raise PartialFailureError(
                order_id=order.id,
                completion_error=completion_error,
                void_error=void_error,
            ) from void_error

        order.transition_to(
            OrderState.CANCELLED,
            occurred_at=self._clock(),
            reason="completion_failed_payment_voided",
            details={"completion_error": str(completion_error)},
        )
        self._repository.save(order)
        return order
