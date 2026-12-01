#!/usr/bin/env bash
# Elysium Godot Toolkit — Idempotent Development & QA Environment Setup
# License: MIT
#
# Installs and verifies all public toolkit dependencies on Ubuntu/Debian Linux
# (x86_64) without modifying global user dotfiles (~/.bashrc, ~/.gitconfig) or
# enabling any paid services/APIs.
#
# Installed components:
#   - Official Godot 4.6.3-stable -> godot-4.6.3 (SHA-512 verified, isolated)
#   - Official Godot 4.7.2-stable -> godot-4.7.2 (SHA-512 verified, isolated)
#   - Isolated Python venv: pytest, ruff, mypy, gdtoolkit, yamllint, pillow, numpy
#   - System QA & headless rendering: shellcheck, xvfb, xauth, mesa-utils
#     (llvmpipe), mesa-vulkan-drivers (Lavapipe), vulkan-tools, jq, curl, wget,
#     unzip, zip, ripgrep
#   - Official actionlint binary (SHA-256 verified)
#   - Isolated markdownlint-cli2 installation via npm (when Node/npm is present)

set -euo pipefail

SCRIPT_NAME="$(basename "$0")"
readonly SCRIPT_NAME

# Pinned official releases and cryptographic digests
readonly GODOT_463_TAG="4.6.3-stable"
readonly GODOT_463_ARCHIVE="Godot_v4.6.3-stable_linux.x86_64.zip"
readonly GODOT_463_BIN_NAME="Godot_v4.6.3-stable_linux.x86_64"
readonly GODOT_463_SHA512="a035258da32b77f966a5376f9fa29c30a6adde826a85ba918e1605bd1fc9823eba7d85f1dd5e748956bd2ba72827c0025ffa11bb82aec91128c407a2e723c99c"

readonly GODOT_472_TAG="4.7.2-stable"
readonly GODOT_472_ARCHIVE="Godot_v4.7.2-stable_linux.x86_64.zip"
readonly GODOT_472_BIN_NAME="Godot_v4.7.2-stable_linux.x86_64"
readonly GODOT_472_SHA512="9aa00f7a605200940bce3027a567b782f49bd8e940dd06ae9e987bd65aee1b1467edd56ed84fcdcbdd44354bf613bdbb4e5d2913e925850368e150c59ed54c65"

readonly ACTIONLINT_VERSION="1.7.12"
readonly ACTIONLINT_ARCHIVE="actionlint_${ACTIONLINT_VERSION}_linux_amd64.tar.gz"
readonly ACTIONLINT_SHA256="8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8"

readonly MARKDOWNLINT_CLI2_VERSION="0.24.2"

readonly PYTHON_PINNED_PACKAGES=(
  "pytest==9.2.0"
  "ruff==0.17.6"
  "mypy==2.4.1"
  "gdtoolkit==4.5.0"
  "yamllint==1.38.0"
  "pillow==13.0.0"
  "numpy==2.5.5"
)

readonly APT_REQUIRED_PACKAGES=(
  git
  ca-certificates
  curl
  wget
  jq
  unzip
  zip
  ripgrep
  shellcheck
  xvfb
  xauth
  mesa-utils
  libgl1
  libgl1-mesa-dri
  mesa-vulkan-drivers
  libvulkan1
  vulkan-tools
  libx11-6
  libxcursor1
  libxinerama1
  libxrandr2
  libxi6
  libxxf86vm1
  libfontconfig1
)

log_info() { printf '[%s] [INFO]  %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"; }
log_ok()   { printf '[%s] [OK]    %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"; }
log_warn() { printf '[%s] [WARN]  %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*" >&2; }
log_err()  { printf '[%s] [ERROR] %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*" >&2; }

TMP_WORK_DIR=""
cleanup() {
  if [[ -n "${TMP_WORK_DIR}" && -d "${TMP_WORK_DIR}" ]]; then
    rm -rf "${TMP_WORK_DIR}"
  fi
}
on_error() {
  local exit_code=$?
  local line_no=${1:-unknown}
  log_err "${SCRIPT_NAME} failed at line ${line_no} with exit code ${exit_code}."
  exit "${exit_code}"
}
trap 'on_error $LINENO' ERR
trap cleanup EXIT

usage() {
  cat <<EOF
Usage: ${SCRIPT_NAME} [options]

Options:
  --prefix <dir>     Installation root for isolated toolchains
                     (default: /opt/elysium-toolkit when root/sudo is available,
                     otherwise \$HOME/.local/share/elysium-toolkit)
  --bin-dir <dir>    Directory for tool symlinks on PATH
                     (default: /usr/local/bin when root/sudo is available,
                     otherwise \$HOME/.local/bin)
  --with-git-lfs     Also install git-lfs via apt (skipped by default unless needed)
  --check-only       Verify installed tools without installing or modifying anything
  -h, --help         Show this help message
EOF
}

WITH_GIT_LFS=0
CHECK_ONLY=0
CUSTOM_PREFIX="${ELYSIUM_TOOLKIT_PREFIX:-}"
CUSTOM_BIN_DIR="${ELYSIUM_TOOLKIT_BIN:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)
      [[ $# -ge 2 ]] || { log_err "--prefix requires a directory argument"; exit 2; }
      CUSTOM_PREFIX="$2"
      shift 2
      ;;
    --bin-dir)
      [[ $# -ge 2 ]] || { log_err "--bin-dir requires a directory argument"; exit 2; }
      CUSTOM_BIN_DIR="$2"
      shift 2
      ;;
    --with-git-lfs)
      WITH_GIT_LFS=1
      shift
      ;;
    --check-only)
      CHECK_ONLY=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      log_err "Unknown argument: $1"
      usage >&2
      exit 2
      ;;
  esac
done

SUDO_CMD=()
HAS_PRIVILEGE=0
if [[ "$(id -u)" -eq 0 ]]; then
  HAS_PRIVILEGE=1
elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
  SUDO_CMD=(sudo)
  HAS_PRIVILEGE=1
fi

if [[ -n "${CUSTOM_PREFIX}" ]]; then
  PREFIX="${CUSTOM_PREFIX}"
elif [[ "${HAS_PRIVILEGE}" -eq 1 ]]; then
  PREFIX="/opt/elysium-toolkit"
else
  PREFIX="${HOME}/.local/share/elysium-toolkit"
fi

if [[ -n "${CUSTOM_BIN_DIR}" ]]; then
  BIN_DIR="${CUSTOM_BIN_DIR}"
elif [[ "${HAS_PRIVILEGE}" -eq 1 ]]; then
  BIN_DIR="/usr/local/bin"
else
  BIN_DIR="${HOME}/.local/bin"
fi

run_fs() {
  local target_dir
  target_dir="$(dirname "$1")"
  if [[ -w "${target_dir}" ]] && { [[ ! -e "$1" ]] || [[ -w "$1" ]]; }; then
    shift
    "$@"
  elif [[ "${HAS_PRIVILEGE}" -eq 1 ]]; then
    shift
    "${SUDO_CMD[@]}" "$@"
  else
    shift
    "$@"
  fi
}

ensure_writable_prefix() {
  if [[ ! -d "${PREFIX}" ]]; then
    if [[ "${HAS_PRIVILEGE}" -eq 1 ]]; then
      "${SUDO_CMD[@]}" mkdir -p "${PREFIX}"
      "${SUDO_CMD[@]}" chown "$(id -u):$(id -g)" "${PREFIX}"
    else
      mkdir -p "${PREFIX}"
    fi
  elif [[ ! -w "${PREFIX}" && "${HAS_PRIVILEGE}" -eq 1 ]]; then
    "${SUDO_CMD[@]}" chown "$(id -u):$(id -g)" "${PREFIX}"
  fi

  if [[ ! -d "${BIN_DIR}" ]]; then
    run_fs "${BIN_DIR}" mkdir -p "${BIN_DIR}"
  fi
}

link_bin() {
  local src="$1"
  local name="$2"
  local dst="${BIN_DIR}/${name}"
  if [[ -L "${dst}" ]] && [[ "$(readlink "${dst}")" == "${src}" ]]; then
    return 0
  fi
  run_fs "${dst}" ln -sfn "${src}" "${dst}"
}

ensure_tmp_dir() {
  if [[ -z "${TMP_WORK_DIR}" ]]; then
    TMP_WORK_DIR="$(mktemp -d -t elysium-env-setup-XXXXXX)"
  fi
}

check_arch() {
  local arch
  arch="$(uname -m)"
  if [[ "${arch}" != "x86_64" ]]; then
    log_err "Unsupported CPU architecture '${arch}'. Official pinned binaries target Linux x86_64."
    exit 1
  fi
}

install_apt_packages() {
  local packages=("${APT_REQUIRED_PACKAGES[@]}")
  if [[ "${WITH_GIT_LFS}" -eq 1 ]]; then
    packages+=("git-lfs")
  fi

  if ! command -v dpkg-query >/dev/null 2>&1 || ! command -v apt-get >/dev/null 2>&1; then
    log_warn "Non-Debian/Ubuntu host detected; skipping apt package installation."
    return 0
  fi

  local missing=()
  local pkg status
  for pkg in "${packages[@]}"; do
    status="$(dpkg-query -W -f='${Status}' "${pkg}" 2>/dev/null || true)"
    if [[ "${status}" != "install ok installed" ]]; then
      missing+=("${pkg}")
    fi
  done

  if ! python3 -m venv --help >/dev/null 2>&1; then
    missing+=("python3-venv")
  fi

  if [[ "${#missing[@]}" -eq 0 ]]; then
    log_ok "All required apt packages (${#packages[@]}) are already installed."
  else
    if [[ "${HAS_PRIVILEGE}" -ne 1 ]]; then
      log_err "Missing apt packages (${missing[*]}) and passwordless sudo/root is unavailable."
      exit 1
    fi
    log_info "Installing missing apt packages (${#missing[@]}): ${missing[*]}"
    "${SUDO_CMD[@]}" env DEBIAN_FRONTEND=noninteractive apt-get update -qq
    "${SUDO_CMD[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
    log_ok "Installed apt packages: ${missing[*]}"
  fi

  if [[ "${WITH_GIT_LFS}" -eq 0 ]]; then
    if command -v git-lfs >/dev/null 2>&1; then
      log_ok "git-lfs already present ($(git-lfs --version | head -n 1))."
    else
      log_info "Skipping git-lfs (no LFS-tracked binary assets in repository; pass --with-git-lfs if needed)."
    fi
  fi

  if command -v gh >/dev/null 2>&1; then
    log_ok "GitHub CLI already present at $(command -v gh) ($(gh --version | head -n 1))."
  else
    log_warn "GitHub CLI (gh) is not installed on PATH. Install gh separately if GitHub API operations are required."
  fi
}

install_godot_release() {
  local tag="$1"
  local archive="$2"
  local bin_name="$3"
  local expected_sha512="$4"
  local link_name="$5"
  local expected_prefix="${tag%-stable}.stable.official"

  local target_dir="${PREFIX}/godot/${tag}"
  local target_bin="${target_dir}/${bin_name}"

  if [[ -x "${target_bin}" ]]; then
    local current_ver
    current_ver="$("${target_bin}" --version 2>/dev/null | head -n 1 || true)"
    if [[ "${current_ver}" == "${expected_prefix}"* ]]; then
      link_bin "${target_bin}" "${link_name}"
      log_ok "Godot ${tag} already installed (${current_ver}) -> ${BIN_DIR}/${link_name}"
      return 0
    fi
    log_warn "Existing Godot binary at ${target_bin} reported unexpected version '${current_ver}'; reinstalling."
  fi

  ensure_tmp_dir
  local dl_dir="${TMP_WORK_DIR}/godot-${tag}"
  mkdir -p "${dl_dir}"

  local base_url="https://github.com/godotengine/godot-builds/releases/download/${tag}"
  log_info "Downloading official Godot ${tag} (${archive})..."
  curl --fail --silent --show-error --location --retry 3 "${base_url}/${archive}" -o "${dl_dir}/${archive}"
  curl --fail --silent --show-error --location --retry 3 "${base_url}/SHA512-SUMS.txt" -o "${dl_dir}/SHA512-SUMS.txt"

  log_info "Verifying SHA-512 integrity for ${archive} (pinned digest + upstream SHA512-SUMS.txt)..."
  (
    cd "${dl_dir}"
    printf '%s  %s\n' "${expected_sha512}" "${archive}" | sha512sum --check --strict >/dev/null
    awk -v file="${archive}" '$2 == file || $2 == "*" file' SHA512-SUMS.txt | sha512sum --check --strict >/dev/null
  )

  mkdir -p "${target_dir}"
  unzip -q -o "${dl_dir}/${archive}" -d "${target_dir}"
  chmod 0755 "${target_bin}"
  link_bin "${target_bin}" "${link_name}"

  local installed_ver
  installed_ver="$("${target_bin}" --version | head -n 1)"
  if [[ "${installed_ver}" != "${expected_prefix}"* ]]; then
    log_err "Installed Godot binary version mismatch: expected prefix '${expected_prefix}', got '${installed_ver}'"
    exit 1
  fi
  log_ok "Installed Godot ${tag} (${installed_ver}) -> ${BIN_DIR}/${link_name}"
}

install_actionlint() {
  local target_dir="${PREFIX}/actionlint/v${ACTIONLINT_VERSION}"
  local target_bin="${target_dir}/actionlint"

  if [[ -x "${target_bin}" ]]; then
    local current_ver
    current_ver="$("${target_bin}" -version 2>/dev/null | head -n 1 || true)"
    if [[ "${current_ver}" == "${ACTIONLINT_VERSION}"* ]]; then
      link_bin "${target_bin}" "actionlint"
      log_ok "actionlint v${ACTIONLINT_VERSION} already installed -> ${BIN_DIR}/actionlint"
      return 0
    fi
  fi

  ensure_tmp_dir
  local dl_dir="${TMP_WORK_DIR}/actionlint"
  mkdir -p "${dl_dir}"

  local base_url="https://github.com/rhysd/actionlint/releases/download/v${ACTIONLINT_VERSION}"
  log_info "Downloading official actionlint v${ACTIONLINT_VERSION}..."
  curl --fail --silent --show-error --location --retry 3 "${base_url}/${ACTIONLINT_ARCHIVE}" -o "${dl_dir}/${ACTIONLINT_ARCHIVE}"
  curl --fail --silent --show-error --location --retry 3 "${base_url}/actionlint_${ACTIONLINT_VERSION}_checksums.txt" -o "${dl_dir}/checksums.txt"

  log_info "Verifying SHA-256 integrity for ${ACTIONLINT_ARCHIVE}..."
  (
    cd "${dl_dir}"
    printf '%s  %s\n' "${ACTIONLINT_SHA256}" "${ACTIONLINT_ARCHIVE}" | sha256sum --check --strict >/dev/null
    awk -v file="${ACTIONLINT_ARCHIVE}" '$2 == file || $2 == "*" file' checksums.txt | sha256sum --check --strict >/dev/null
  )

  mkdir -p "${target_dir}"
  tar -xzf "${dl_dir}/${ACTIONLINT_ARCHIVE}" -C "${target_dir}" actionlint
  chmod 0755 "${target_bin}"
  link_bin "${target_bin}" "actionlint"
  log_ok "Installed actionlint v$("${target_bin}" -version | head -n 1) -> ${BIN_DIR}/actionlint"
}

install_python_venv() {
  local venv_dir="${PREFIX}/venv"
  local venv_py="${venv_dir}/bin/python"
  local venv_pip="${venv_dir}/bin/pip"

  if [[ ! -x "${venv_py}" ]]; then
    log_info "Creating isolated Python virtual environment at ${venv_dir}..."
    python3 -m venv "${venv_dir}"
  fi

  local needs_install=0
  local frozen pkg_spec
  frozen="$("${venv_pip}" list --format=freeze 2>/dev/null | tr '[:upper:]' '[:lower:]' || true)"
  for pkg_spec in "${PYTHON_PINNED_PACKAGES[@]}"; do
    local lower_spec
    lower_spec="$(printf '%s' "${pkg_spec}" | tr '[:upper:]' '[:lower:]')"
    if ! grep -qxF "${lower_spec}" <<<"${frozen}"; then
      needs_install=1
      break
    fi
  done

  if [[ "${needs_install}" -eq 0 ]]; then
    log_ok "Isolated Python venv at ${venv_dir} already matches all pinned packages."
  else
    log_info "Installing pinned Python QA & rendering-diff packages into ${venv_dir}..."
    "${venv_pip}" install --no-input --disable-pip-version-check --quiet --upgrade pip
    "${venv_pip}" install --no-input --disable-pip-version-check --quiet "${PYTHON_PINNED_PACKAGES[@]}"
    log_ok "Installed Python packages in ${venv_dir}: ${PYTHON_PINNED_PACKAGES[*]}"
  fi

  local wrapper_tmp
  ensure_tmp_dir
  wrapper_tmp="${TMP_WORK_DIR}/elysium-python"
  cat >"${wrapper_tmp}" <<EOF
#!/usr/bin/env bash
exec "${venv_py}" "\$@"
EOF
  chmod 0755 "${wrapper_tmp}"
  local wrapper_dst="${BIN_DIR}/elysium-python"
  if [[ -L "${wrapper_dst}" ]] || ! cmp -s "${wrapper_tmp}" "${wrapper_dst}" 2>/dev/null; then
    run_fs "${wrapper_dst}" rm -f "${wrapper_dst}"
    run_fs "${wrapper_dst}" cp "${wrapper_tmp}" "${wrapper_dst}"
    run_fs "${wrapper_dst}" chmod 0755 "${wrapper_dst}"
  fi

  local tool
  for tool in pytest ruff mypy gdlint gdformat gdparse gdradon yamllint; do
    if [[ -x "${venv_dir}/bin/${tool}" ]]; then
      link_bin "${venv_dir}/bin/${tool}" "${tool}"
    fi
  done
}

install_markdownlint() {
  local node_dir="${PREFIX}/node"
  local target_bin="${node_dir}/node_modules/.bin/markdownlint-cli2"

  if [[ -x "${target_bin}" ]]; then
    local current_out current_ver
    current_out="$("${target_bin}" --version 2>/dev/null || true)"
    current_ver="${current_out%%$'\n'*}"
    if [[ "${current_ver}" == *"v${MARKDOWNLINT_CLI2_VERSION}"* ]]; then
      link_bin "${target_bin}" "markdownlint-cli2"
      log_ok "markdownlint-cli2 v${MARKDOWNLINT_CLI2_VERSION} already installed -> ${BIN_DIR}/markdownlint-cli2"
      return 0
    fi
  fi

  if ! command -v npm >/dev/null 2>&1; then
    log_warn "npm is not installed; skipping markdownlint-cli2 installation."
    return 0
  fi

  log_info "Installing markdownlint-cli2@${MARKDOWNLINT_CLI2_VERSION} in isolated prefix ${node_dir}..."
  mkdir -p "${node_dir}"
  npm install --prefix "${node_dir}" --no-audit --no-fund --loglevel=error --save-exact "markdownlint-cli2@${MARKDOWNLINT_CLI2_VERSION}"
  link_bin "${target_bin}" "markdownlint-cli2"
  log_ok "Installed markdownlint-cli2 v${MARKDOWNLINT_CLI2_VERSION} -> ${BIN_DIR}/markdownlint-cli2"
}

verify_environment() {
  log_info "Running functional verification of installed tools..."
  local failures=0

  check_cmd() {
    local label="$1"
    shift
    local out first_line
    if out="$("$@" 2>&1)"; then
      first_line="${out%%$'\n'*}"
      log_ok "$(printf '%-22s %s' "${label}:" "${first_line}")"
    else
      log_err "$(printf '%-22s FAILED (%s)' "${label}:" "$*")"
      failures=$((failures + 1))
    fi
  }

  check_cmd "git" git --version
  if command -v gh >/dev/null 2>&1; then
    check_cmd "gh" gh --version
  fi
  check_cmd "godot-4.6.3" "${BIN_DIR}/godot-4.6.3" --version
  check_cmd "godot-4.7.2" "${BIN_DIR}/godot-4.7.2" --version
  check_cmd "elysium-python" "${BIN_DIR}/elysium-python" --version
  check_cmd "pytest" "${BIN_DIR}/pytest" --version
  check_cmd "ruff" "${BIN_DIR}/ruff" --version
  check_cmd "mypy" "${BIN_DIR}/mypy" --version
  check_cmd "gdlint" "${BIN_DIR}/gdlint" --version
  check_cmd "gdformat" "${BIN_DIR}/gdformat" --version
  check_cmd "shellcheck" shellcheck --version
  check_cmd "yamllint" "${BIN_DIR}/yamllint" --version
  check_cmd "actionlint" "${BIN_DIR}/actionlint" -version
  if [[ -x "${BIN_DIR}/markdownlint-cli2" ]]; then
    check_cmd "markdownlint-cli2" "${BIN_DIR}/markdownlint-cli2" --version
  fi
  check_cmd "jq" jq --version
  check_cmd "curl" curl --version
  check_cmd "wget" wget --version
  check_cmd "unzip" unzip -v
  check_cmd "zip" zip -v
  check_cmd "rg" rg --version

  # Verify Pillow and NumPy inside isolated venv
  local py_libs
  if py_libs="$("${BIN_DIR}/elysium-python" -c 'import PIL, numpy; print(f"Pillow {PIL.__version__}, NumPy {numpy.__version__}")' 2>&1)"; then
    log_ok "$(printf '%-22s %s' "Pillow + NumPy:" "${py_libs}")"
  else
    log_err "Pillow + NumPy verification failed: ${py_libs}"
    failures=$((failures + 1))
  fi

  # Verify Xvfb + Mesa OpenGL software rasterizer (llvmpipe)
  local gl_renderer
  if gl_renderer="$(xvfb-run -a glxinfo -B 2>/dev/null | awk -F': ' '/OpenGL renderer string/ {print $2; exit}')" && [[ -n "${gl_renderer}" ]]; then
    log_ok "$(printf '%-22s %s' "Xvfb + OpenGL:" "${gl_renderer}")"
  else
    log_err "Xvfb + OpenGL (glxinfo) verification failed."
    failures=$((failures + 1))
  fi

  # Verify Vulkan software rasterizer (Lavapipe)
  local vk_device
  if vk_device="$(vulkaninfo --summary 2>/dev/null | awk -F'= ' '/deviceName/ {gsub(/^[ \t]+/, "", $2); print $2; exit}')" && [[ -n "${vk_device}" ]]; then
    log_ok "$(printf '%-22s %s' "Vulkan (Lavapipe):" "${vk_device}")"
  else
    log_err "Vulkan (vulkaninfo --summary) verification failed."
    failures=$((failures + 1))
  fi

  if [[ -d "${PREFIX}" ]]; then
    log_info "Toolkit footprint in ${PREFIX}: $(du -sh "${PREFIX}" | awk '{print $1}')"
  fi
  log_info "Root filesystem free space: $(df -h / | awk 'NR==2 {print $4 " available (" $5 " used)"}')"

  if [[ "${failures}" -gt 0 ]]; then
    log_err "Verification completed with ${failures} failed check(s)."
    exit 1
  fi
  log_ok "Environment setup and verification succeeded."
}

main() {
  check_arch
  log_info "Starting Elysium Godot Toolkit environment setup (prefix=${PREFIX}, bin=${BIN_DIR})"
  if [[ "${CHECK_ONLY}" -eq 1 ]]; then
    verify_environment
    return 0
  fi
  ensure_writable_prefix
  install_apt_packages
  install_godot_release "${GODOT_463_TAG}" "${GODOT_463_ARCHIVE}" "${GODOT_463_BIN_NAME}" "${GODOT_463_SHA512}" "godot-4.6.3"
  install_godot_release "${GODOT_472_TAG}" "${GODOT_472_ARCHIVE}" "${GODOT_472_BIN_NAME}" "${GODOT_472_SHA512}" "godot-4.7.2"
  install_actionlint
  install_python_venv
  install_markdownlint
  verify_environment
}

main
