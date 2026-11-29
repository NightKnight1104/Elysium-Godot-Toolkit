# Roadmap

## 0.1.0 — verified diagnostic baseline

- [x] Independent minimal project with synthetic textures and MIT license.
- [x] ResourceLoader investigation notes, limitations and manual run instructions.
- [x] Repeatable diagnostic runner, summary format and Python unit tests.
- [x] CI configuration for 4.6.3 and 4.7.2.
- [ ] Inspect actual CI results and independently verify the standalone reproduction.
- [ ] Review current upstream fixes and duplicate reports.
- [ ] Confirm documentation, reproducibility, licensing and release gate; tag only after maintainer approval.

## Later milestones

- [x] Standalone Godot 4 Performance Monitor module (`perf_monitor/addons/elysium_perf_monitor/`), demo scene, CSV/JSON export, and multi-version headless + Xvfb tests (candidate pending maintainer review).
- [x] Idempotent Linux cloud/CI environment setup script (`tools/setup_environment.sh`) and cross-agent governance docs (`AGENTS.md`, `docs/`).
- [ ] Ownership-aware texture queue: isolated API, cancellation, cache lifetime, renderer/thread safety and regression tests before publication.
- [ ] Visual comparison tooling with deterministic input scenes and documented tolerances.
- [ ] Resource/performance reporting tools and asset provenance utilities.

No external adoption or timeline is promised. These are engineering goals, not shipped features.
