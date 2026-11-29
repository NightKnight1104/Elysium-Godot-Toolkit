# Test status

## Local Python verification — 2026-11-29

Python 3.13.5, standard library only. Command: `python -m unittest discover -s tests -v`.

Result: 11 of 11 unit tests passed on the authoring environment. Covered success, explicit leak-warning classification, incomplete counts, nonzero exits, timeouts, missing/duplicate summaries, engine errors, impossible cache counts, and argument bounds. These tests use constructed log fixtures; they are not Godot executions.

File SHA-256 at local test time:

- `tools/run_probe.py`: ddb8f2e8c8a1e044e46230ca3583b6040cc39435558c5b9c44bf76686458386b
- `tests/test_run_probe.py`: 2cb97f2a8bd9b301f3d1d75bae81154a024909cc7708e543727e59b14cff2ebf

## Independent runtime verification — 2026-11-29

The public Toolkit baseline was `87a9c2e29c9fa30372de15a4d5f4532e4a15bf68`. Both binaries reported official stable builds. The release archive digests were checked against the Godot release metadata. All runs used Linux headless, a temporary import, separate XDG profiles, three cycles per process and fresh processes. Each of the four batch configurations below used two processes, each of which completed 36 request/get pairs with zero failed pairs and process exit 0.

| Godot build | Batch size | Shutdown warning | Cache-retention observations per process |
|---|---:|---:|---|
| `4.6.3.stable.official.7d41c59c4` | 1 | 2/2 | 31, 32 |
| `4.6.3.stable.official.7d41c59c4` | 12 | 2/2 | 22, 18 |
| `4.7.2.stable.official.ed1daf0bf` | 1 | 0/2 | 0, 0 |
| `4.7.2.stable.official.ed1daf0bf` | 12 | 0/2 | 0, 0 |

The counts in the last column measure cache observations after release. Multiple observations can refer to the same resource. The 4.7.2 result applies to these runs and settings. Results on other platforms and renderers remain untested.

GitHub recorded both matrix jobs as successful on the same baseline, including checksum validation, Python unit tests, serial and batched diagnostic smoke tests, and artifact upload. The job statuses were verified. Artifact retrieval returned HTTP 403 during this review, so the table uses independent local runs. [CI run](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/actions/runs/46259289890)

## v0.1.0 release check

- [x] Run the standalone probe on both supported diagnostic builds in serial and batched modes.
- [x] Confirm that a failed Godot launch preserves evidence and returns nonzero. Check both legacy and counted shutdown warnings in the runner tests.
- [x] Review the published source and existing upstream reports. Record the scope of the standalone observations.
- [ ] Verify the matrix on the final release candidate SHA and review its public contents and licensing.
- [ ] Obtain maintainer approval for the release candidate and tag.
