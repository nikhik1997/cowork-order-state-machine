from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from order_state_machine.domain import OrderAction, OrderState
from order_state_machine.errors import InvalidTransition, PartialFailureError
from order_state_machine.infrastructure import (
    AuthorizationBehavior,
    CompletionBehavior,
    InMemoryOrderRepository,
    ScenarioRegistry,
    SimulationScenario,
    StubCompletionGateway,
    StubPaymentGateway,
    VoidBehavior,
)
from order_state_machine.service import OrderService



class StepClock:
    """Deterministic clock that advances one second per call."""

    def __init__(self) -> None:
        self._current = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        value = self._current
        self._current += timedelta(seconds=1)
        return value


def build_service() -> tuple[OrderService, InMemoryOrderRepository, ScenarioRegistry]:
    repository = InMemoryOrderRepository()
    scenarios = ScenarioRegistry()
    service = OrderService(
        repository=repository,
        payment_gateway=StubPaymentGateway(scenarios),
        completion_gateway=StubCompletionGateway(scenarios),
        clock=StepClock(),
    )
    return service, repository, scenarios


def test_happy_path() -> None:
    service, _repository, scenarios = build_service()
    order = service.create_order(Decimal("125.00"), "usd")
    scenarios.set(order.id, SimulationScenario())

    authorized = service.advance_order(order.id, OrderAction.AUTHORIZE_PAYMENT)
    completed = service.advance_order(order.id, OrderAction.COMPLETE)

    assert authorized.state is OrderState.PAYMENT_AUTHORIZED
    assert authorized.payment_authorization_id == f"auth_{order.id.hex}"
    assert completed.state is OrderState.COMPLETE
    assert [entry.to_state for entry in completed.history] == [
        OrderState.INITIALIZED,
        OrderState.PAYMENT_AUTHORIZED,
        OrderState.COMPLETE,
    ]
    assert [entry.reason for entry in completed.history] == [
        "order_created",
        "payment_authorized",
        "order_completed",
    ]
    assert completed.history == sorted(
        completed.history, key=lambda entry: entry.occurred_at
    )
    assert all(entry.occurred_at.tzinfo is not None for entry in completed.history)


def test_payment_decline_rejects_without_cleanup() -> None:
    service, _repository, scenarios = build_service()
    order = service.create_order(Decimal("50.00"), "USD")
    scenarios.set(
        order.id,
        SimulationScenario(authorization=AuthorizationBehavior.DECLINE),
    )

    rejected = service.advance_order(order.id, OrderAction.AUTHORIZE_PAYMENT)

    assert rejected.state is OrderState.REJECTED
    assert rejected.payment_authorization_id is None
    assert rejected.history[-1].reason == "payment_declined"
    assert "payment_error" in rejected.history[-1].details


def test_completion_failure_with_successful_void_cancels_order() -> None:
    service, _repository, scenarios = build_service()
    order = service.create_order(Decimal("90.00"), "USD")
    scenarios.set(
        order.id,
        SimulationScenario(
            completion=CompletionBehavior.FAIL,
            void=VoidBehavior.SUCCEED,
        ),
    )
    service.advance_order(order.id, OrderAction.AUTHORIZE_PAYMENT)

    cancelled = service.advance_order(order.id, OrderAction.COMPLETE)

    assert cancelled.state is OrderState.CANCELLED
    assert cancelled.history[-1].reason == "completion_failed_payment_voided"
    assert "completion_error" in cancelled.history[-1].details


def test_completion_failure_with_failed_void_requires_attention() -> None:
    service, repository, scenarios = build_service()
    order = service.create_order(Decimal("200.00"), "USD")
    scenarios.set(
        order.id,
        SimulationScenario(
            completion=CompletionBehavior.FAIL,
            void=VoidBehavior.FAIL,
        ),
    )
    service.advance_order(order.id, OrderAction.AUTHORIZE_PAYMENT)

    with pytest.raises(PartialFailureError):
        service.advance_order(order.id, OrderAction.COMPLETE)

    persisted = repository.get(order.id)
    assert persisted is not None
    assert persisted.state is OrderState.NEEDS_ATTENTION
    assert persisted.history[-1].reason == "completion_failed_and_payment_void_failed"
    assert set(persisted.history[-1].details) == {
        "completion_error",
        "void_error",
    }


def test_invalid_transition_is_rejected_before_external_work() -> None:
    service, _repository, _scenarios = build_service()
    order = service.create_order(Decimal("20.00"), "USD")

    with pytest.raises(InvalidTransition) as error:
        service.advance_order(order.id, OrderAction.COMPLETE)

    assert error.value.from_state is OrderState.INITIALIZED
    assert error.value.to_state is OrderState.COMPLETE
    assert service.get_order(order.id).state is OrderState.INITIALIZED
