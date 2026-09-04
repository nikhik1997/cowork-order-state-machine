from __future__ import annotations

from fastapi.testclient import TestClient


def create_order(client: TestClient, simulation: dict[str, str] | None = None) -> dict:
    payload: dict = {"amount": "125.00", "currency": "usd"}
    if simulation is not None:
        payload["simulation"] = simulation
    response = client.post("/orders", json=payload)
    assert response.status_code == 201
    return response.json()


def advance(client: TestClient, order_id: str, action: str):
    return client.post(
        f"/orders/{order_id}/advance",
        json={"action": action},
    )


def test_create_advance_and_query_happy_path(client: TestClient) -> None:
    created = create_order(client)
    order_id = created["id"]

    authorized = advance(client, order_id, "authorize_payment")
    completed = advance(client, order_id, "complete")
    queried = client.get(f"/orders/{order_id}")

    assert authorized.status_code == 200
    assert authorized.json()["state"] == "payment_authorized"
    assert completed.status_code == 200
    assert completed.json()["state"] == "complete"
    assert queried.status_code == 200
    assert queried.json() == completed.json()
    assert [entry["to_state"] for entry in queried.json()["history"]] == [
        "initialized",
        "payment_authorized",
        "complete",
    ]


def test_payment_decline_is_a_rejected_business_outcome(client: TestClient) -> None:
    created = create_order(
        client,
        {
            "authorization": "decline",
            "completion": "succeed",
            "void": "succeed",
        },
    )

    response = advance(client, created["id"], "authorize_payment")

    assert response.status_code == 200
    assert response.json()["state"] == "rejected"
    assert response.json()["history"][-1]["reason"] == "payment_declined"


def test_partial_failure_is_surfaced_and_remains_queryable(client: TestClient) -> None:
    created = create_order(
        client,
        {
            "authorization": "succeed",
            "completion": "fail",
            "void": "fail",
        },
    )
    order_id = created["id"]
    assert advance(client, order_id, "authorize_payment").status_code == 200

    failed = advance(client, order_id, "complete")
    queried = client.get(f"/orders/{order_id}")

    assert failed.status_code == 502
    assert failed.json()["error"] == "partial_failure"
    assert failed.json()["current_state"] == "needs_attention"
    assert set(failed.json()["details"]) == {
        "completion_error",
        "void_error",
    }
    assert queried.status_code == 200
    assert queried.json()["state"] == "needs_attention"


def test_invalid_transition_returns_conflict(client: TestClient) -> None:
    created = create_order(client)

    response = advance(client, created["id"], "complete")

    assert response.status_code == 409
    assert response.json()["error"] == "invalid_transition"
    assert response.json()["from_state"] == "initialized"
    assert response.json()["to_state"] == "complete"


def test_unknown_order_returns_not_found(client: TestClient) -> None:
    response = client.get("/orders/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404
    assert response.json()["error"] == "order_not_found"
