"""FastAPI transport layer and application composition."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .domain import Order, OrderAction, OrderState
from .errors import InvalidTransition, OrderNotFound, PartialFailureError
from .infrastructure import (
    AuthorizationBehavior,
    CompletionBehavior,
    InMemoryOrderRepository,
    ScenarioRegistry,
    SimulationScenario,
    StubCompletionGateway,
    StubPaymentGateway,
    VoidBehavior,
)
from .service import OrderService


class SimulationRequest(BaseModel):
    """Demo-only controls for deterministic success and failure paths."""

    model_config = ConfigDict(extra="forbid")

    authorization: AuthorizationBehavior = AuthorizationBehavior.SUCCEED
    completion: CompletionBehavior = CompletionBehavior.SUCCEED
    void: VoidBehavior = VoidBehavior.SUCCEED

    def to_domain(self) -> SimulationScenario:
        return SimulationScenario(
            authorization=self.authorization,
            completion=self.completion,
            void=self.void,
        )


class CreateOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    currency: str = Field(min_length=3, max_length=3, pattern=r"^[A-Za-z]{3}$")
    simulation: SimulationRequest = Field(default_factory=SimulationRequest)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.upper()


class AdvanceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: OrderAction


class StateHistoryResponse(BaseModel):
    from_state: OrderState | None
    to_state: OrderState
    occurred_at: datetime
    reason: str
    details: dict[str, str]


class OrderResponse(BaseModel):
    id: UUID
    amount: Decimal
    currency: str
    state: OrderState
    payment_authorization_id: str | None
    history: list[StateHistoryResponse]


@dataclass(slots=True)
class ApplicationContainer:
    repository: InMemoryOrderRepository
    scenarios: ScenarioRegistry
    service: OrderService

    @classmethod
    def build(cls) -> "ApplicationContainer":
        repository = InMemoryOrderRepository()
        scenarios = ScenarioRegistry()
        payment_gateway = StubPaymentGateway(scenarios)
        completion_gateway = StubCompletionGateway(scenarios)
        service = OrderService(
            repository=repository,
            payment_gateway=payment_gateway,
            completion_gateway=completion_gateway,
        )
        return cls(repository=repository, scenarios=scenarios, service=service)


def order_response(order: Order) -> OrderResponse:
    """Convert the domain aggregate into an API response model."""

    return OrderResponse(
        id=order.id,
        amount=order.amount,
        currency=order.currency,
        state=order.state,
        payment_authorization_id=order.payment_authorization_id,
        history=[
            StateHistoryResponse(
                from_state=entry.from_state,
                to_state=entry.to_state,
                occurred_at=entry.occurred_at,
                reason=entry.reason,
                details=entry.details,
            )
            for entry in order.history
        ],
    )


def create_app(container: ApplicationContainer | None = None) -> FastAPI:
    """Build the FastAPI app, optionally with an injected test container."""

    app_container = container or ApplicationContainer.build()
    app = FastAPI(
        title="Order State Machine",
        version="0.1.0",
        description=(
            "A prototype checkout order state machine with stage-dependent "
            "failure recovery."
        ),
    )
    app.state.container = app_container

    @app.exception_handler(OrderNotFound)
    async def handle_not_found(_request: Any, error: OrderNotFound) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={
                "error": "order_not_found",
                "message": str(error),
                "order_id": str(error.order_id),
            },
        )

    @app.exception_handler(InvalidTransition)
    async def handle_invalid_transition(
        _request: Any, error: InvalidTransition
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "error": "invalid_transition",
                "message": str(error),
                "from_state": error.from_state.value,
                "to_state": error.to_state.value,
            },
        )

    @app.exception_handler(PartialFailureError)
    async def handle_partial_failure(
        _request: Any, error: PartialFailureError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=502,
            content={
                "error": "partial_failure",
                "message": str(error),
                "order_id": str(error.order_id),
                "current_state": OrderState.NEEDS_ATTENTION.value,
                "details": {
                    "completion_error": str(error.completion_error),
                    "void_error": str(error.void_error),
                },
            },
        )

    @app.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/orders",
        response_model=OrderResponse,
        status_code=201,
        tags=["orders"],
    )
    def create_order(request: CreateOrderRequest) -> OrderResponse:
        order = app_container.service.create_order(
            amount=request.amount,
            currency=request.currency,
        )
        app_container.scenarios.set(order.id, request.simulation.to_domain())
        return order_response(order)

    @app.post(
        "/orders/{order_id}/advance",
        response_model=OrderResponse,
        tags=["orders"],
    )
    def advance_order(order_id: UUID, request: AdvanceOrderRequest) -> OrderResponse:
        order = app_container.service.advance_order(order_id, request.action)
        return order_response(order)

    @app.get(
        "/orders/{order_id}",
        response_model=OrderResponse,
        tags=["orders"],
    )
    def get_order(order_id: UUID) -> OrderResponse:
        return order_response(app_container.service.get_order(order_id))

    return app
