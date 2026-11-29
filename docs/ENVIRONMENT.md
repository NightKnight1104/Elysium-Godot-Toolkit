# Development and Testing Environment

This document records the verified Linux cloud/CI toolchain for `Elysium-Godot-Toolkit`, how to provision fresh environments reproducibly via `tools/setup_environment.sh`, and known environment boundaries.

## 1. Ephemeral Cloud VM Assumptions

Cloud agent VMs and CI runners are ephemeral:

- Root filesystem changes (`/usr`, `/opt`, `/var`) reset when a new VM is provisioned or woken after an idle stop, whereas `/home` may or may not persist depending on session lifecycle.
- Never rely on manual one-off installations. Always bootstrap fresh environments with `bash tools/setup_environment.sh`.
- `tools/setup_environment.sh` is **idempotent**, non-interactive, verifies cryptographic checksums on downloaded binaries, isolates Python and Node packages under `/opt/elysium-toolkit` (or `--prefix`), exposes executables via `/usr/local/bin` (or `--bin-dir`), and **does not modify user dotfiles** (`~/.bashrc`, `~/.gitconfig`) or activate paid services.

## 2. Verified Toolchain Inventory (Ubuntu 24.04.5 LTS x86_64)

Verified on an Ubuntu 24.04.5 LTS (`x86_64`, Kernel `6.18.57`, 2 vCPUs, 7.8 GiB RAM, ~85 GiB free disk, no hardware GPU) cloud environment:

| Category | Tool / Binary | Verified Version | Path | Integrity / Isolation |
| :--- | :--- | :--- | :--- | :--- |
| **Godot 4.6** | `godot-4.6.3` | `4.6.3.stable.official.7d41c59c4` | `/usr/local/bin/godot-4.6.3` -> `/opt/elysium-toolkit/godot/4.6.3-stable/` | Official GitHub release + pinned SHA-512 & upstream `SHA512-SUMS.txt` |
| **Godot 4.7** | `godot-4.7.2` | `4.7.2.stable.official.ed1daf0bf` | `/usr/local/bin/godot-4.7.2` -> `/opt/elysium-toolkit/godot/4.7.2-stable/` | Official GitHub release + pinned SHA-512 & upstream `SHA512-SUMS.txt` |
| **VCS & GitHub** | `git` / `gh` | `2.56.1` / `2.103.3` | `/usr/bin/git`, `/opt/antigravity/bin/gh` | Preinstalled system / plugin binaries |
| **Python Runtime** | `elysium-python` | `Python 3.12.16` | `/usr/local/bin/elysium-python` -> `/opt/elysium-toolkit/venv/bin/python` | Dedicated `venv` at `/opt/elysium-toolkit/venv` |
| **Python Test / QA** | `pytest`, `ruff`, `mypy` | `9.2.0`, `0.17.6`, `2.4.1` | `/opt/elysium-toolkit/venv/bin/*` | Pinned in isolated `venv` |
| **GDScript QA** | `gdlint`, `gdformat` (`gdtoolkit`) | `4.5.0` | `/usr/local/bin/{gdlint,gdformat}` | Pinned in isolated `venv` |
| **Workflow & YAML QA** | `actionlint`, `yamllint` | `1.7.12`, `1.38.0` | `/usr/local/bin/{actionlint,yamllint}` | `actionlint` SHA-256 verified; `yamllint` in isolated `venv` |
| **Shell & Docs QA** | `shellcheck`, `markdownlint-cli2` | `0.9.0`, `0.24.2` | `/usr/bin/shellcheck`, `/usr/local/bin/markdownlint-cli2` | `apt` + isolated npm prefix `/opt/elysium-toolkit/node` |
| **Imaging / Math** | `Pillow`, `NumPy` | `13.0.0`, `2.5.5` | Imported via `elysium-python` | Pinned in isolated `venv` |
| **Display / OpenGL SW** | `xvfb-run`, `glxinfo` (Mesa `llvmpipe`) | `Xvfb 21.1.12`, `Mesa 25.2.8` (`LLVM 20.1.2`) | `/usr/bin/{xvfb-run,glxinfo}` | Ubuntu `apt` (`xvfb`, `libgl1-mesa-dri`, `mesa-utils`) |
| **Vulkan SW** | `vulkaninfo` (Mesa `Lavapipe`) | `Vulkan 1.4.318` / `vulkan-tools 1.3.275` | `/usr/bin/vulkaninfo` | Ubuntu `apt` (`mesa-vulkan-drivers`, `vulkan-tools`) |
| **CLI Utilities** | `jq`, `curl`, `wget`, `unzip`, `zip`, `rg` | `1.7`, `8.5.0`, `1.21.4`, `6.00`, `3.0`, `14.1.0` | `/usr/bin/*` | Ubuntu `apt` |

### Disk Footprint

- `/opt/elysium-toolkit` total footprint: **`520 MiB`**
  - `godot/4.6.3-stable`: ~142 MiB
  - `godot/4.7.2-stable`: ~148 MiB
  - `venv/` (Python QA + `gdtoolkit` + `Pillow` + `NumPy`): ~205 MiB
  - `node/` (`markdownlint-cli2`): ~19 MiB
  - `actionlint/`: ~5 MiB
- Additional `apt` packages (`shellcheck`, `mesa-utils`, `mesa-vulkan-drivers`, `vulkan-tools`): ~123 MiB unpacked.

## 3. Running `tools/setup_environment.sh`

```bash
# Standard installation (uses /opt/elysium-toolkit and /usr/local/bin when root/sudo is available)
bash tools/setup_environment.sh

# Non-root local user installation
bash tools/setup_environment.sh --prefix "$HOME/.local/share/elysium-toolkit" --bin-dir "$HOME/.local/bin"

# Read-only verification without modifying the system
bash tools/setup_environment.sh --check-only

# Optional: include git-lfs if binary LFS assets are introduced in the future
bash tools/setup_environment.sh --with-git-lfs
```

### Important Note on `PATH` Precedence (`elysium-python`)

Some cloud developer images preinstall global `pipx` wrappers under `/opt/pipx/bin` ahead of `/usr/local/bin` on `PATH`. Because `Pillow` and `NumPy` are installed exclusively inside `/opt/elysium-toolkit/venv`, always invoke Python tests and runners through `elysium-python` (for example `elysium-python -m pytest -v`, `elysium-python -m mypy`, `elysium-python -m ruff`) so the isolated toolkit virtual environment is guaranteed to be active without altering `~/.bashrc`.

## 4. Antigravity Project Environment Setup Script

In **Google Antigravity** (`Settings -> Projects -> Environment -> Setup script`), configure the following snippet so every newly booted cloud microVM provisions the toolkit environment automatically:

```bash
#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/home/antigravity/NightKnight1104/Elysium-Godot-Toolkit"
if [[ -x "${REPO_DIR}/tools/setup_environment.sh" ]]; then
  bash "${REPO_DIR}/tools/setup_environment.sh"
fi
```

## 5. Known Environment Limitations

1. **No Hardware GPU:** Both OpenGL (`gl_compatibility` on Mesa `llvmpipe`) and Vulkan (`forward_plus` on Mesa `Lavapipe`) run on the CPU in headless cloud VMs and standard GitHub Actions runners. They validate shader compilation, draw-call submission, viewport readback, and UI layout, **not** real hardware GPU frame times or driver behavior.
2. **Xvfb V-Sync Warning on `gl_compatibility`:** Under `xvfb-run` with `gl_compatibility`, Godot logs a benign engine startup warning (`WARNING: Could not set V-Sync mode, as changing V-Sync mode is not supported by the graphics driver`). This is expected on virtual X11 framebuffers without hardware scanout.
3. **Intentionally Separated Godot Binaries:** No unversioned `godot` symlink is created by `setup_environment.sh`. Callers must explicitly specify `godot-4.6.3` or `godot-4.7.2` so cross-version tests can never accidentally run against the wrong engine binary.
4. **Deferred Heavy Tools:** `git-lfs`, Blender, and GPU-specific profilers are intentionally omitted until a concrete toolkit module requires them.
