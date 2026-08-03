.PHONY: run test test-app test-agentic demo metrics reset

run:
	python3 -m app.main

test:
	python3 -m unittest discover -s tests -v

test-app:
	python3 -m unittest tests.test_app_unit tests.test_app_integration -v

test-agentic:
	python3 -m unittest tests.test_agentic -v

demo:
	python3 scripts/demo.py

metrics:
	python3 -m agentic.cli metrics

reset:
	python3 scripts/reset_demo.py

