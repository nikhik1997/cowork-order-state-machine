# Order State Machine

A small FastAPI service that models checkout order transitions and applies different recovery behavior based on the stage at which a failure occurs.

The implementation intentionally stays prototype-sized: the state machine is explicit, external operations are behind interfaces, storage is in memory, and the four requested success/failure paths are covered by tests.

## State model

```mermaid
stateDiagram-v2
    [*] --> initialized
    initialized --> payment_authorized: authorization succeeds
    initialized --> rejected: payment declined
    payment_authorized --> complete: completion succeeds
    payment_authorized --> cancelled: completion fails, void succeeds
    payment_authorized --> needs_attention: completion fails, void fails
```

`complete`, `rejected`, `cancelled`, and `needs_attention` are terminal in this prototype. Every transition is validated and appended to order history with a timezone-aware UTC timestamp, reason, and relevant diagnostic details.

## Why this design

- **Order owns transition rules.** The aggregate is the single place that decides whether one state may move to another.
- **OrderService owns orchestration.** It coordinates payment authorization, completion, compensation, persistence, and error propagation.
- **Gateways are interfaces.** Payment and completion behavior can be replaced without changing the state machine.
- **Partial failures are durable before they are surfaced.** When completion and void both fail, the service first saves `needs_attention`, then raises a structured error. The API returns HTTP `502`, and the order remains queryable for manual resolution.
- **Demo behavior stays outside the domain.** API simulation settings configure deterministic stubs through a scenario registry; they are not stored on the order itself.

## Project structure

```text
src/order_state_machine/
  api.py             FastAPI routes, schemas, and exception mapping
  domain.py          Order states, valid transitions, and history
  errors.py          Typed business and partial-failure errors
  infrastructure.py  In-memory repository and deterministic stubs
  ports.py           Repository/payment/completion interfaces
  service.py         Stage-dependent orchestration and compensation
  main.py            ASGI entry point
tests/
  test_service.py    Domain-service scenarios, including all required cases
  test_api.py        HTTP behavior and persisted partial-failure checks
```

## Run locally

Python 3.11 or newer is required.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
pytest
uvicorn order_state_machine.main:app --reload
```

On Windows PowerShell, activate the environment with:

```powershell
.venv\Scripts\Activate.ps1
```

Open the interactive API documentation at `http://127.0.0.1:8000/docs`.

## Run with Docker

```bash
docker build -t order-state-machine .
docker run --rm -p 8000:8000 order-state-machine
```

## API

### Create an order

```bash
curl -s -X POST http://127.0.0.1:8000/orders \
  -H "Content-Type: application/json" \
  -d '{"amount":"125.00","currency":"USD"}'
```

The response starts in `initialized` and includes its history. Keep the returned `id` for later calls.

### Advance an order

Authorize payment:

```bash
curl -s -X POST http://127.0.0.1:8000/orders/ORDER_ID/advance \
  -H "Content-Type: application/json" \
  -d '{"action":"authorize_payment"}'
```

Complete the order:

```bash
curl -s -X POST http://127.0.0.1:8000/orders/ORDER_ID/advance \
  -H "Content-Type: application/json" \
  -d '{"action":"complete"}'
```

Query current state and full history:

```bash
curl -s http://127.0.0.1:8000/orders/ORDER_ID
```

## Exercise the failure paths

The optional `simulation` object is only a control surface for the stub adapters.

| Scenario | Create-order simulation | Result |
|---|---|---|
| Happy path | omit `simulation` | `initialized -> payment_authorized -> complete` |
| Payment decline | `{"authorization":"decline","completion":"succeed","void":"succeed"}` | `rejected` |
| Completion fails, void succeeds | `{"authorization":"succeed","completion":"fail","void":"succeed"}` | `cancelled` |
| Completion and void fail | `{"authorization":"succeed","completion":"fail","void":"fail"}` | `needs_attention` plus HTTP `502` |

For example, create an order that will reach the partial-failure path:

```bash
curl -s -X POST http://127.0.0.1:8000/orders \
  -H "Content-Type: application/json" \
  -d '{
    "amount":"125.00",
    "currency":"USD",
    "simulation":{
      "authorization":"succeed",
      "completion":"fail",
      "void":"fail"
    }
  }'
```

After authorizing that order, the `complete` action returns a structured error similar to:

```json
{
  "error": "partial_failure",
  "message": "Order completion failed and the authorized payment could not be voided; order ... requires manual attention",
  "order_id": "...",
  "current_state": "needs_attention",
  "details": {
    "completion_error": "Stub completion operation failed",
    "void_error": "Stub gateway failed to void payment authorization"
  }
}
```

## Tests

The suite includes the four requested cases:

1. Happy path
2. Payment decline
3. Completion failure with successful void
4. Completion failure with failed void

It also verifies invalid-transition handling, HTTP conflict/not-found responses, timestamped history, and that `needs_attention` is persisted before the partial-failure error is returned.

```bash
pytest
```

## Tradeoffs

- **In-memory persistence:** keeps the prototype focused, but data is lost on restart and multiple service instances would not share state.
- **Synchronous calls:** easy to follow, but production integrations would need timeouts, retries, idempotency, and careful handling of uncertain provider outcomes.
- **No same-order concurrency control:** repository access is thread-safe, but simultaneous commands for one order are not protected by optimistic version checks.
- **Simulation controls in the request:** useful for a reviewable demo; a real API would receive payment details/tokens and provider behavior would come from actual integrations.
- **Manual resolution is modeled, not implemented:** `needs_attention` clearly surfaces the issue, but no operator workflow is included.

## With more time

I would add a durable database with optimistic locking, idempotency keys for every command, an outbox for reliable downstream events, explicit provider timeout/retry policies, structured observability and alerts for `needs_attention`, authentication/authorization, and a manual-resolution endpoint with an auditable operator workflow. I would also evaluate an asynchronous workflow for long-running completion and compensation while preserving the same domain transition rules.
