# Test status

## Local Python verification — 2026-11-29

Python 3.13.5, standard library only. Command: `python -m unittest discover -s tests -v`.

Result: 11 of 11 unit tests passed on the authoring environment. Covered success, explicit leak-warning classification, incomplete counts, nonzero exits, timeouts, missing/duplicate summaries, engine errors, impossible cache counts, and argument bounds. These tests use constructed log fixtures; they are not Godot executions.

File SHA-256 at local test time:

- `tools/run_probe.py`: ddb8f2e8c8a1e044e46230ca3583b6040cc39435558c5b9c44bf76686458386b
- `tests/test_run_probe.py`: 2cb97f2a8bd9b301f3d1d75bae81154a024909cc7708e543727e59b14cff2ebf

## Runtime verification

No local Godot binary was available in the authoring environment. The standalone probe has not yet been runtime-validated. The CI workflow targets official Linux builds 4.6.3 and 4.7.2, with a SHA-512 download-integrity check. Review logs and JSON artifacts before interpreting a workflow status. A green experiment may explicitly report an observed leak warning; it is not a guarantee of leak-free engine behavior.

Pending: independent review, runtime results, current upstream comparison, renderer/platform boundaries. Do not convert private-project measurements into standalone-toolkit test results.
