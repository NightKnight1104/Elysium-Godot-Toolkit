# Asset Pipeline & Validation Toolkit — Architecture & Scope

## 1. Purpose & Audience

The **Elysium Asset Pipeline & Validation Toolkit** (`asset_pipeline/`) is a standalone, MIT-licensed quality-assurance module for Godot 4 (`4.6.3-stable` and `4.7.2-stable`) and Python 3.10+. It enables independent studios, technical artists, and automated CI pipelines to audit entire 3D/2D asset libraries **before** untrusted or unoptimized assets enter production branches.

## 2. Explicit Scope Boundaries Across the Elysium Godot Toolkit

To keep every module focused and composable, this toolkit enforces strict non-duplication boundaries:

| Toolkit Module | Primary Responsibility | Boundary vs. Asset Pipeline Toolkit |
| --- | --- | --- |
| **Asset Pipeline & Validation (`asset_pipeline/`)** | Library-wide inventory, 3D geometry & LOD validation, `.import` & analytical VRAM audits, dependency graphs, SPDX provenance/licensing, Editor Audit Panel, and audit-to-audit CI regression checks. | Read-only auditor: never mutates source assets, packs PBR channels, or captures rendered frame screenshots. |
| **PBR Material Toolkit** | ORM channel packing, DirectX/OpenGL normal conversion, roughness/metallic adjustment, `.tres` `StandardMaterial3D` generation, and studio sphere previews. | Asset Pipeline inspects existing textures/materials and `.import` flags without duplicating texture processing or material authoring. |
| **Performance Monitor** | Live runtime FPS, monotonic frame-interval, CPU process, and viewport GPU frame-time telemetry inside running scenes. | Asset Pipeline performs static/headless pre-runtime asset & analytical VRAM audits (`measured_hardware_vram_bytes = null`). |
| **Visual Regression Toolkit** | Deterministic scene rendering, pixel/perceptual image comparison, and visual diff artifacts. | Asset Pipeline compares structured `audit_report.json` asset metrics rather than rendered viewport screenshots. |
| **ResourceLoader Diagnostics** | Runtime load-failure diagnostics and fallback instrumentation. | Asset Pipeline statically and headlessly audits project-wide dependency graphs, UIDs, cycles, and case-sensitivity prior to runtime. |

## 3. Architecture Overview

```mermaid
flowchart TD
    CLI["CLI: tools/run_asset_pipeline.py"] --> Engine["audit_engine.py"]
    Engine --> Scanner["scanner.py (SHA-256 + Incremental Cache)"]
    Engine --> GLTF["gltf_inspector.py (Binary GLB / glTF 2.0)"]
    Engine --> Tex["texture_and_import.py (PNG/JPG/WebP/SVG/.import + Est. VRAM)"]
    Engine --> Bridge["godot_bridge.py (Optional Isolated Headless Godot 4)"]
    Engine --> Budgets["budgets_and_lod.py (JSON/TOML Profiles + LOD Chains)"]
    Engine --> Deps["dependencies.py (UIDs, Cycles, Case Mismatch, Uncertain Orphans)"]
    Engine --> Prov["provenance_db.py (SPDX License & Checksum Audit)"]
    Engine --> Reports["reporting.py / comparison.py (JSON, Safe CSV, Offline HTML)"]

    Editor["Godot 4 EditorPlugin: plugin.gd"] --> Panel["audit_panel.gd (Asset Audit Bottom Panel)"]
    Panel --> Core["audit_scanner_core.gd (Stepped Non-Instantiating SceneState/Mesh Core)"]
```

## 4. Repository Layout

- `asset_pipeline/python/` — Pure Python 3.10+ inspection, budget, LOD, dependency, provenance, comparison, reporting, and safety modules.
- `asset_pipeline/godot/` — Self-contained Godot 4 demo project including:
  - `addons/elysium_asset_pipeline/` — Drop-in `@tool` `EditorPlugin` (`plugin.cfg`, `plugin.gd`, `audit_panel.gd`, `audit_scanner_core.gd`).
  - `demo_assets/` — Compact 100% synthetic 3D `.glb` props, LOD chains, 2-bone skinned mesh, morph-target mesh, textures, `.import` sidecars, `.svg`, `.tres`, `.tscn`, and isolated `quarantined_invalid/` negative test cases.
  - `provenance_db.json` — Complete SPDX provenance database for the demo assets.
- `asset_pipeline/examples/` — Starter `budgets_example.json`, `budgets_example.toml`, and `provenance_example.json`.
- `tools/run_asset_pipeline.py` — Standalone CLI entry point.
- `tests/asset_pipeline/` — Automated unit, security, scalability, and live Godot `4.6.3` & `4.7.2` (`headless`, `gl_compatibility`, `forward_plus`) test suite.

## 5. Five-Minute Quickstart

### A. Command-Line Audit (Without Godot Required)

```bash
python3 tools/run_asset_pipeline.py validate \
  --project-root asset_pipeline/godot \
  --profile balanced \
  --output-dir /tmp/audit_out
```

### B. Full Native Inspection With Godot 4.6.3 or 4.7.2

```bash
python3 tools/run_asset_pipeline.py validate \
  --project-root asset_pipeline/godot \
  --godot-bin godot-4.6.3 \
  --require-godot \
  --strict-provenance \
  --pixel-fingerprints \
  --output-dir /tmp/audit_out_godot --overwrite-output
```

### C. Installing the Godot 4 Editor Plugin in Your Own Project

1. Copy `asset_pipeline/godot/addons/elysium_asset_pipeline/` into `res://addons/elysium_asset_pipeline/` in your Godot 4 project.
2. Open **Project -> Project Settings -> Plugins** and enable **Elysium Asset Pipeline & Validation**.
3. Open the **Asset Audit** tab in the bottom dock, select a starter profile (`balanced`, `low_spec`, or `high_detail`), and click **Scan Assets**.
