"""Ports that isolate the domain service from infrastructure."""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol
from uuid import UUID

from .domain import Order


class OrderRepository(Protocol):
    """Persistence abstraction for orders."""

    def add(self, order: Order) -> None:
        """Add a new order."""

        ...

    def get(self, order_id: UUID) -> Order | None:
        """Return an order or None when it does not exist."""

        ...

    def save(self, order: Order) -> None:
        """Persist an updated order."""

        ...


class PaymentGateway(Protocol):
    """Interface for payment authorization and compensation."""

    def authorize(self, order_id: UUID, amount: Decimal, currency: str) -> str:
        """Authorize payment and return an authorization ID."""

        ...

    def void(self, order_id: UUID, authorization_id: str) -> None:
        """Void a prior authorization or raise PaymentVoidFailed."""

        ...


class CompletionGateway(Protocol):
    """Interface for the operation that completes ticket delivery."""

    def complete(self, order_id: UUID) -> None:
        """Complete the order or raise CompletionFailed."""

        ...
