#!/usr/bin/env bash
# =============================================================================
# install.sh — Deploy Linux Personal Assistant via Docker Compose (tanpa venv)
#
# Cara pakai:
#   cd ~/assistant && ./install.sh
#
# Opsi:
#   --skip-build         # Skip docker compose build
#   --systemd            # Install systemd wrapper (butuh sudo)
#   --help               # Bantuan
# =============================================================================

set -euo pipefail

ASSISTANT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${ASSISTANT_DIR}"

SKIP_BUILD=false
INSTALL_SYSTEMD=false

for arg in "$@"; do
    case "$arg" in
        --skip-build) SKIP_BUILD=true ;;
        --systemd)    INSTALL_SYSTEMD=true ;;
        --help|-h)
            echo "Penggunaan: $0 [opsi]"
            echo "  --skip-build  Skip docker compose build"
            echo "  --systemd     Install systemd wrapper (butuh sudo)"
            echo "  --help        Tampilkan bantuan"
            exit 0
            ;;
        *) echo "Opsi tidak dikenal: $arg"; exit 1 ;;
    esac
done

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
NC='\033[0m'

section() { echo -e "\n${CYAN}=== ${1} ===${NC}"; }
success() { echo -e "  ${GREEN}✓${NC} ${1}"; }
warning() { echo -e "  ${YELLOW}⚠${NC}  ${1}"; }
error()   { echo -e "  ${RED}✗${NC} ${1}"; }
info()    { echo -e "  ${1}"; }
abort()   { echo -e "${RED}GAGAL:${NC} ${1}"; exit 1; }

section "1/4 — Cek Docker"
command -v docker >/dev/null 2>&1 || abort "Docker belum terinstal. Install Docker Engine + Compose plugin dulu."
docker info >/dev/null 2>&1 || abort "Docker daemon tidak bisa diakses. Jalankan sebagai user yang punya akses Docker (atau sudo)."
docker compose version >/dev/null 2>&1 || abort "Docker Compose plugin belum ada (docker compose)."
success "Docker dan Docker Compose siap"

section "2/4 — Konfigurasi .env"
ENV_FILE="${ASSISTANT_DIR}/.env"
if [[ ! -f "${ENV_FILE}" ]]; then
    cp "${ASSISTANT_DIR}/.env.example" "${ENV_FILE}"
    success ".env dibuat dari .env.example"
fi

get_env() { grep -E "^${1}=" "${ENV_FILE}" | tail -n1 | cut -d= -f2- || true; }
set_env() {
    local key="$1" value="$2"
    if grep -qE "^${key}=" "${ENV_FILE}"; then
        sed -i "s|^${key}=.*|${key}=${value}|" "${ENV_FILE}"
    else
        echo "${key}=${value}" >> "${ENV_FILE}"
    fi
}

if [[ -z "$(get_env TELEGRAM_BOT_TOKEN)" || "$(get_env TELEGRAM_BOT_TOKEN)" == "your_token_here" ]]; then
    read -r -p "  TELEGRAM_BOT_TOKEN: " TOKEN_INPUT
    [[ -n "${TOKEN_INPUT}" ]] && set_env TELEGRAM_BOT_TOKEN "${TOKEN_INPUT}"
fi

if [[ -z "$(get_env TELEGRAM_OWNER_ID)" || "$(get_env TELEGRAM_OWNER_ID)" == "123456789" ]]; then
    read -r -p "  TELEGRAM_OWNER_ID: " OWNER_INPUT
    [[ -n "${OWNER_INPUT}" ]] && set_env TELEGRAM_OWNER_ID "${OWNER_INPUT}"
fi

chmod 600 "${ENV_FILE}"
mkdir -p "${ASSISTANT_DIR}/data"
chmod +x "${ASSISTANT_DIR}/run_mcp.sh" 2>/dev/null || true
success ".env siap (permission 600), data dir siap"

section "3/4 — Build & jalankan container"
if [[ "${SKIP_BUILD}" == false ]]; then
    docker compose build
    success "Image berhasil dibuild"
fi
docker compose up -d
success "Container berjalan"

section "4/4 — Systemd (opsional)"
if [[ "${INSTALL_SYSTEMD}" == true ]]; then
    GENERATED="$(mktemp)"
    sed -e "s|__ASSISTANT_DIR__|${ASSISTANT_DIR}|g" \
        "${ASSISTANT_DIR}/assistant.service" > "${GENERATED}"
    sudo cp "${GENERATED}" /etc/systemd/system/assistant.service
    rm -f "${GENERATED}"
    sudo systemctl daemon-reload
    sudo systemctl enable --now assistant
    success "Systemd wrapper terinstall"
else
    info "Systemd wrapper dilewati (Docker restart=unless-stopped sudah auto-start saat boot)."
fi

echo ""
echo -e "${GREEN}Instalasi selesai.${NC}"
echo "  Logs    : docker compose logs -f assistant"
echo "  Status  : docker compose ps"
echo "  Restart : docker compose restart assistant"
echo "  Stop    : docker compose down"
echo ""
echo "Login/otorisasi OpenCode di container (sekali saja):"
echo "  docker compose run --rm assistant opencode auth login"
