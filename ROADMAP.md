# Roadmap

## 0.1.0 — verified diagnostic baseline

- [x] Independent minimal project with synthetic textures and MIT license.
- [x] ResourceLoader investigation notes, limitations and manual run instructions.
- [x] Repeatable diagnostic runner, summary format and Python unit tests.
- [x] CI configuration for 4.6.3 and 4.7.2.
- [x] Inspect the CI job results and independently verify the standalone probe.
- [x] Review current upstream source and related reports.
- [ ] Complete the [release check](docs/TEST_STATUS.md#v010-release-check) on the final candidate and obtain maintainer approval.

## Later milestones

- Ownership-aware texture queue: isolated API, cancellation, cache lifetime, renderer/thread safety and regression tests before publication.
- Visual comparison tooling with deterministic input scenes and documented tolerances.
- Resource/performance reporting tools and asset provenance utilities.

No external adoption or timeline is promised. These are engineering goals, not shipped features.
