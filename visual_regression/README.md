# Elysium Visual Regression Toolkit (`visual_regression/`)

A standalone, zero-paid-dependency **Visual Regression & Automated Screenshot QA Toolkit** for **Godot 4** (verified on official Linux builds `4.6.3-stable` and `4.7.2-stable` across both `gl_compatibility` and `forward_plus`).

## Directory Layout

- `visual_regression/godot/`: Standalone Godot 4 demo project and reusable addon (`addons/elysium_visual_regression/`) containing `ElysiumVrCaptureRig`, CLI batch runner `vr_capture_runner.tscn`, two procedural 3D PBR/shader/shadow/transparency showcase scenes (`scenes/`), and deterministic GDScript verification (`tests/test_vr_capture.gd`).
- `visual_regression/python/`: Typed Python 3.10+ engine (`Pillow` + `NumPy` only) implementing objective image metrics (`metrics.py`), unnormalized diff & fixed-scale `[0..255]` heatmaps (`diff_visuals.py`), SHA-256 baseline provenance (`baseline.py`), isolated Godot capture runner (`runner.py`), offline escaped HTML/JSON reports (`report.py`), and CLI (`cli.py`).
- `visual_regression/examples/`: Ready-to-run multi-scene/multi-camera suite manifest (`capture_suite_default.json`) and ROI/regional tolerance configuration (`comparison_rules_example.json`).
- `tools/run_visual_regression.py`: Standalone CLI entrypoint.
- `tests/visual_regression/`: Deterministic unit tests + live `2 x 2` (`4.6.3` / `4.7.2` x `gl_compatibility` / `forward_plus`) dual-process repeatability and regression integration suite.
- `docs/visual_regression/`: Complete English documentation (architecture, metric definitions, baseline/mask rules, CLI reference, testing record, development log, and handover notes).

## Quickstart

```bash
# 1. Ensure environment is provisioned
bash tools/setup_environment.sh

# 2. Capture baseline candidates using Godot 4.7.2 under Xvfb (Forward+)
elysium-python tools/run_visual_regression.py capture \
  --godot godot-4.7.2 \
  --manifest visual_regression/examples/capture_suite_default.json \
  --renderer forward_plus \
  --xvfb \
  --output evidence/vr_captures

# 3. Explicitly register SHA-256 verified baselines
elysium-python tools/run_visual_regression.py baseline-create \
  --baseline-dir evidence/vr_baselines \
  --capture-dir evidence/vr_captures \
  --commit-sha "$(git rev-parse HEAD)"

# 4. Run a visual regression suite check and generate JSON + offline HTML reports
elysium-python tools/run_visual_regression.py suite \
  --baseline-dir evidence/vr_baselines \
  --godot godot-4.7.2 \
  --manifest visual_regression/examples/capture_suite_default.json \
  --renderer forward_plus \
  --xvfb \
  --output evidence/vr_report
```

See [`docs/visual_regression/README.md`](../docs/visual_regression/README.md) for full integration instructions, mathematical definitions, and CLI documentation.
