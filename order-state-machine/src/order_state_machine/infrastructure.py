"""In-memory persistence and deterministic external-service stubs."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from threading import RLock
from uuid import UUID

from .domain import Order
from .errors import CompletionFailed, PaymentDeclined, PaymentVoidFailed


class AuthorizationBehavior(StrEnum):
    SUCCEED = "succeed"
    DECLINE = "decline"


class CompletionBehavior(StrEnum):
    SUCCEED = "succeed"
    FAIL = "fail"


class VoidBehavior(StrEnum):
    SUCCEED = "succeed"
    FAIL = "fail"


@dataclass(frozen=True, slots=True)
class SimulationScenario:
    """Demo-only behavior consumed by the deterministic gateway stubs."""

    authorization: AuthorizationBehavior = AuthorizationBehavior.SUCCEED
    completion: CompletionBehavior = CompletionBehavior.SUCCEED
    void: VoidBehavior = VoidBehavior.SUCCEED


class InMemoryOrderRepository:
    """Thread-safe process-local repository suitable for a prototype."""

    def __init__(self) -> None:
        self._orders: dict[UUID, Order] = {}
        self._lock = RLock()

    def add(self, order: Order) -> None:
        with self._lock:
            if order.id in self._orders:
                raise ValueError(f"Order {order.id} already exists")
            self._orders[order.id] = deepcopy(order)

    def get(self, order_id: UUID) -> Order | None:
        with self._lock:
            order = self._orders.get(order_id)
            return deepcopy(order) if order is not None else None

    def save(self, order: Order) -> None:
        with self._lock:
            if order.id not in self._orders:
                raise ValueError(f"Order {order.id} does not exist")
            self._orders[order.id] = deepcopy(order)


class ScenarioRegistry:
    """Stores per-order stub behavior without leaking it into the domain model."""

    def __init__(self) -> None:
        self._scenarios: dict[UUID, SimulationScenario] = {}
        self._lock = RLock()

    def set(self, order_id: UUID, scenario: SimulationScenario) -> None:
        with self._lock:
            self._scenarios[order_id] = scenario

    def get(self, order_id: UUID) -> SimulationScenario:
        with self._lock:
            return self._scenarios.get(order_id, SimulationScenario())


class StubPaymentGateway:
    """Deterministic payment adapter used by the runnable prototype."""

    def __init__(self, scenarios: ScenarioRegistry) -> None:
        self._scenarios = scenarios

    def authorize(self, order_id: UUID, amount: Decimal, currency: str) -> str:
        del amount, currency
        scenario = self._scenarios.get(order_id)
        if scenario.authorization is AuthorizationBehavior.DECLINE:
            raise PaymentDeclined("Stub gateway declined payment authorization")
        return f"auth_{order_id.hex}"

    def void(self, order_id: UUID, authorization_id: str) -> None:
        del authorization_id
        scenario = self._scenarios.get(order_id)
        if scenario.void is VoidBehavior.FAIL:
            raise PaymentVoidFailed("Stub gateway failed to void payment authorization")


class StubCompletionGateway:
    """Deterministic adapter for the downstream completion operation."""

    def __init__(self, scenarios: ScenarioRegistry) -> None:
        self._scenarios = scenarios

    def complete(self, order_id: UUID) -> None:
        scenario = self._scenarios.get(order_id)
        if scenario.completion is CompletionBehavior.FAIL:
            raise CompletionFailed("Stub completion operation failed")
