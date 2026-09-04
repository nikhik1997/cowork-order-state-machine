.PHONY: install test run

install:
	python -m pip install -e ".[dev]"

test:
	pytest

run:
	uvicorn order_state_machine.main:app --reload
