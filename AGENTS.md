# AGENTS.md — Development Rules and Cross-Agent Coordination

This document defines binding engineering, safety, and coordination rules for all human maintainers and autonomous AI contributors working on `NightKnight1104/Elysium-Godot-Toolkit`.

## 1. Repository Scope and Public Boundary

- **Repository:** `NightKnight1104/Elysium-Godot-Toolkit`
- **Integration branch:** `main`
- **License:** MIT (see `LICENSE`)
- **Target engines:** Godot 4, specifically official builds `4.6.3-stable` and `4.7.2-stable`
- **Primary languages:** GDScript (typed) and Python 3.10+

**Strict Isolation Rule:** This repository contains only standalone, open-source diagnostics and performance utilities licensed under MIT. Never read from, modify, or copy code, assets, logs, machine paths, credentials, or internal history from any private project into this repository, pull requests, issues, or commit messages.

## 2. Team Roles and Responsibilities

| Role / Contributor | Responsibility |
| :--- | :--- |
| **Project Maintainer** | Final architectural sign-off, merge decisions on `main`, and release tagging. |
| **Coordinator / Technical QA (ChatGPT)** | Cross-team task planning, technical quality control, and specification review. |
| **Co-Developer & Reviewer (Codex)** | Independent implementation, cross-version diagnostic validation, and code review. |
| **Toolkit Developer (Antigravity)** | Autonomous development of standalone public toolkit modules, reproducible environment scripts, tests, and documentation. |
| **Downstream Game Lead (Claude Code)** | Consumer of published toolkit findings/modules in separate downstream projects (does not push private code here). |

## 3. Mandatory Pre-Flight Protocol

Before starting any new work package, every contributor or agent **must**:

1. Run `git fetch --all --prune` and verify the exact commit SHA of `origin/main`.
2. Inspect open Pull Requests (`gh pr list --state open`), active remote branches, and recent GitHub Actions runs (`gh run list`).
3. Read `docs/HANDOVER.md`, `NEXT_TASK.md`, `docs/DEVELOPMENT_LOG.md`, and the central GitHub coordination issue **`Elysium Godot Toolkit – AI Teamboard`** ([#2](https://github.com/NightKnight1104/Elysium-Godot-Toolkit/issues/2)).
4. Reserve the work package on a public GitHub issue and post a reservation entry on the **AI Teamboard** before pushing code, ensuring zero overlap with another contributor's active branch or PR.

## 4. Branching, Pull Request, and Safety Rules

- **Dedicated feature branches only:** Work on a scoped branch (for example `antigravity/<topic>` or `codex/<topic>`). Never push directly to `main`.
- **Do not touch foreign branches or PRs:** Never force-push, commit to, merge, or close another contributor's branch or pull request unless explicitly instructed by the maintainer.
- **Draft Pull Requests:** Open finished work packages as **Draft Pull Requests** against `main` with English descriptions, exact tested commit SHAs, executed test commands, and known limitations.
- **No automated releases or upstream spam:** Never create git tags/releases without maintainer approval, and never file automated issues or PRs against upstream projects (such as `godotengine/godot`).
- **Conflict minimization:** Place new modules, tests, and documentation in self-contained directories (`perf_monitor/`, `tests/perf_monitor/`, dedicated `docs/` files) whenever another PR is modifying shared baseline files.

## 5. Engineering and Verification Standards

- **Cloud VM ephemerality:** Never assume local VM state or chat history persists across sessions. Persist all architectural context, decisions, and handovers in GitHub (`docs/` and the AI Teamboard). Bootstrap fresh Linux environments via `bash tools/setup_environment.sh`.
- **Honest telemetry and test reporting:**
  - Clearly separate measured CPU wall-clock frame deltas, Godot `Performance` singleton counters, and hardware GPU timestamp queries.
  - Never substitute fabricated `0` values for unavailable metrics; represent unavailable data explicitly (`null` in JSON/GDScript dictionaries, empty cells in CSV).
  - Never claim tests passed unless they were actually executed. Distinguish headless execution, CPU software rasterization (`Xvfb` + Mesa `llvmpipe`/`Lavapipe`), and real hardware GPU testing.
- **Required quality checks before opening/updating a PR:**
  - `shellcheck` on shell scripts
  - `actionlint` and `yamllint` on GitHub Actions workflows
  - `markdownlint-cli2` on added/updated documentation
  - `gdformat --check` and `gdlint` (`gdtoolkit`) on module GDScript files
  - `ruff check`, `ruff format --check`, `mypy`, and `pytest` (via `elysium-python`)
  - Headless execution on both `godot-4.6.3` and `godot-4.7.2` (plus `Xvfb` `gl_compatibility` and `forward_plus` checks for UI/rendering modules)

## 6. Language Policy

- All repository code comments, commit messages, pull requests, GitHub issues, and technical documentation **must be written in English**.
- Direct status reports to the project maintainer in interactive sessions follow the maintainer's requested language.
