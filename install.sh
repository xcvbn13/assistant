#!/usr/bin/env bash
# =============================================================================
# install.sh — Instalasi otomatis Personal Assistant di Raspberry Pi
#
# Cara pakai:
#   1. Clone proyek ini ke ~/assistant
#   2. cd ~/assistant && ./install.sh
#
# Opsi:
#   ./install.sh              # Instalasi interaktif (tanya .env)
#   ./install.sh --skip-venv  # Skip pembuatan virtual env
#   ./install.sh --no-stt     # Skip voice transcription (faster-whisper)
#   ./install.sh --help       # Bantuan
# =============================================================================

set -euo pipefail

# ─── Konfigurasi ──────────────────────────────────────────────────────────────
ASSISTANT_DIR="${HOME}/assistant"
VENV_DIR="${ASSISTANT_DIR}/.venv"
SERVICE_FILE="${ASSISTANT_DIR}/assistant.service"
SYSTEMD_DIR="/etc/systemd/system"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

SKIP_VENV=false
SKIP_STT=false

# ─── Parse argumen ────────────────────────────────────────────────────────────
for arg in "$@"; do
    case "$arg" in
        --skip-venv) SKIP_VENV=true ;;
        --no-stt)    SKIP_STT=true ;;
        --help|-h)
            echo "Penggunaan: $0 [opsi]"
            echo "  --skip-venv   Skip pembuatan virtual env & pip install"
            echo "  --no-stt      Skip instalasi voice transcription"
            echo "  --help        Tampilkan bantuan"
            exit 0
            ;;
    esac
done

# ─── Fungsi ────────────────────────────────────────────────────────────────────
section()  { echo -e "\n${CYAN}===${NC} ${1} ${CYAN}===${NC}"; }
success()  { echo -e "  ${GREEN}✓${NC} ${1}"; }
warning()  { echo -e "  ${YELLOW}⚠${NC}  ${1}"; }
error()    { echo -e "  ${RED}✗${NC} ${1}"; }
abort()    { echo -e "${RED}GAGAL:${NC} ${1}"; exit 1; }
info()     { echo -e "  ${1}"; }

check_cmd() {
    if command -v "$1" &>/dev/null; then
        success "$1 terinstal ($(command -v "$1"))"
        return 0
    else
        warning "$1 belum terinstal"
        return 1
    fi
}

# ─── Header ────────────────────────────────────────────────────────────────────
clear
echo -e "${CYAN}"
echo "  ╔══════════════════════════════════════════╗"
echo "  ║     Personal Assistant — Instalasi       ║"
echo "  ║     Raspberry Pi (RPi OS / Debian)       ║"
echo "  ╚══════════════════════════════════════════╝"
echo -e "${NC}"

# ─── 1. Prasyarat ─────────────────────────────────────────────────────────────
section "1/8 — Memeriksa sistem"

if [[ ! -d "${ASSISTANT_DIR}" ]]; then
    abort "Direktori ${ASSISTANT_DIR} tidak ditemukan. Clone proyek dulu: git clone <url> ~/assistant"
fi

if [[ "$(uname -m)" != aarch64 && "$(uname -m)" != armv7l ]]; then
    warning "Arsitektur: $(uname -m). RPi biasanya aarch64. Pastikan ini memang Raspberry Pi."
fi

success "Direktori asisten: ${ASSISTANT_DIR}"
success "Arsitektur: $(uname -m)"

check_cmd python3 || NEED_PYTHON=true
check_cmd git      || NEED_GIT=true
check_cmd curl     || NEED_CURL=true
check_cmd ffmpeg   || NEED_FFMPEG=true

# ─── 2. Install system dependencies ────────────────────────────────────────────
section "2/8 — Install system dependencies"

if [[ "${NEED_PYTHON:-false}" == true || "${NEED_GIT:-false}" == true || \
      "${NEED_CURL:-false}" == true || "${NEED_FFMPEG:-false}" == true ]]; then
    info "Menginstall package yang diperlukan..."
    sudo apt update -qq && sudo apt install -y -qq python3 python3-venv python3-pip git ffmpeg curl
    success "Semua system dependencies terinstal"
else
    success "Semua system dependencies sudah tersedia"
fi

# Pre-populasi SSH host keys — mencegah "Host key verification failed" saat git clone
info "Pre-populasi SSH host keys untuk GitHub & GitLab..."
mkdir -p ~/.ssh && chmod 700 ~/.ssh
for host in github.com gitlab.com; do
    if ssh-keyscan -H "$host" >> ~/.ssh/known_hosts 2>/dev/null; then
        success "Host key $host ditambahkan"
    else
        warning "Gagal menambahkan host key $host (mungkin tidak ada internet?)"
    fi
done

# Generate SSH key untuk akses git (jika belum ada)
info "Memeriksa SSH key..."
if [[ -f ~/.ssh/id_ed25519 && -f ~/.ssh/id_ed25519.pub ]]; then
    success "SSH key sudah ada: $(cat ~/.ssh/id_ed25519.pub | cut -d' ' -f1-2)"
else
    info "Membuat SSH key baru..."
    ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 -N "" -q
    chmod 600 ~/.ssh/id_ed25519
    chmod 644 ~/.ssh/id_ed25519.pub
    PUBLIC_KEY=$(cat ~/.ssh/id_ed25519.pub)
    success "SSH key dibuat"
    echo ""
    echo -e "${YELLOW}  ╔════════════════════════════════════════════════════════════╗${NC}"
    echo -e "${YELLOW}  ║  Tambahkan deploy key ini ke GitHub/GitLab repo kamu     ║${NC}"
    echo -e "${YELLOW}  ╚════════════════════════════════════════════════════════════╝${NC}"
    echo ""
    echo "  $PUBLIC_KEY"
    echo ""
    echo -e "  GitHub: Repo Settings → Deploy Keys → Add deploy key"
    echo -e "  GitLab: Repo Settings → Repository → Deploy Keys"
    echo ""
fi

# ─── 3. Install opencode ──────────────────────────────────────────────────────
section "3/8 — Install opencode CLI"

NEED_AUTH=false

if check_cmd opencode; then
    success "opencode sudah terinstal"
else
    info "Menginstall opencode..."
    curl -fsSL https://opencode.ai/install.sh | bash
    if check_cmd opencode; then
        success "opencode berhasil terinstal"
    else
        abort "Gagal menginstall opencode. Coba manual: curl -fsSL https://opencode.ai/install.sh | bash"
    fi
fi

# ─── 4. Verifikasi autentikasi opencode ────────────────────────────────────────
section "4/8 — Verifikasi opencode & provider"

info "Memeriksa status autentikasi opencode..."
if opencode models 2>/dev/null | grep -q "opencode-go/deepseek"; then
    success "opencode sudah terautentikasi — model DeepSeek Go tersedia"
else
    echo ""
    echo -e "${YELLOW}  ╔══════════════════════════════════════════════════════════╗${NC}"
    echo -e "${YELLOW}  ║  opencode BELUM terautentikasi ke provider DeepSeek Go  ║${NC}"
    echo -e "${YELLOW}  ╚══════════════════════════════════════════════════════════╝${NC}"
    echo ""
    echo -e "  Jalankan perintah berikut untuk login:"
    echo ""
    echo -e "    ${GREEN}opencode providers${NC}"
    echo ""
    echo -e "  Lalu pilih ${CYAN}opencode-go${NC} dan masukkan API key kamu."
    echo -e "  (Dapatkan API key dari ${CYAN}https://opencode.ai/auth${NC})"
    echo ""
    echo -e "  Setelah selesai, jalan kan ulang script ini."
    echo ""
    NEED_AUTH=true
fi

# ─── 5. Virtual environment ───────────────────────────────────────────────────
section "5/8 — Virtual environment & dependencies"

if [[ "$SKIP_VENV" == true ]]; then
    warning "Melewati virtual env (--skip-venv)"
else
    if [[ -d "${VENV_DIR}" ]]; then
        info "Virtual env sudah ada, memperbarui dependencies..."
    else
        info "Membuat virtual environment..."
        python3 -m venv "${VENV_DIR}"
        success "Virtual env dibuat di ${VENV_DIR}"
    fi

    info "Menginstall Python dependencies..."
    "${VENV_DIR}/bin/pip" install -q -r "${ASSISTANT_DIR}/requirements.txt"
    chmod +x "${ASSISTANT_DIR}/run_mcp.sh" 2>/dev/null || true
    success "Python dependencies terinstal"

    # Voice transcription (opsional)
    if [[ "$SKIP_STT" == false ]]; then
        info "Menginstall faster-whisper untuk voice transcription..."
        if "${VENV_DIR}/bin/pip" install -q faster-whisper 2>/dev/null; then
            success "faster-whisper terinstal — voice siap digunakan"
        else
            warning "faster-whisper gagal terinstal (mungkin issue ARM)."
            warning "Set stt.enabled: false di config.yaml jika tidak butuh voice."
        fi
    else
        warning "Melewati voice transcription (--no-stt). Set stt.enabled: false di config.yaml."
    fi
fi

# ─── 6. File .env ─────────────────────────────────────────────────────────────
section "6/8 — Konfigurasi .env"

ENV_FILE="${ASSISTANT_DIR}/.env"

if [[ -f "${ENV_FILE}" ]] && grep -q "TELEGRAM_BOT_TOKEN=" "${ENV_FILE}" 2>/dev/null; then
    TOKEN_VAL=$(grep "TELEGRAM_BOT_TOKEN=" "${ENV_FILE}" | cut -d= -f2)
    if [[ -n "${TOKEN_VAL}" && "${TOKEN_VAL}" != "your_token_here" ]]; then
        success ".env sudah dikonfigurasi"
    else
        warning ".env ada tapi token kosong"
        NEED_ENV=true
    fi
else
    warning ".env belum ada atau belum lengkap"
    NEED_ENV=true
fi

if [[ "${NEED_ENV:-false}" == true ]]; then
    echo ""
    echo -e "  ${CYAN}═══ Konfigurasi Telegram Bot ═══${NC}"
    echo ""
    echo -e "  Masukkan token bot Telegram kamu:"
    echo -e "  (Dapatkan dari ${CYAN}@BotFather${NC} di Telegram)"
    echo ""
    read -r -p "  TELEGRAM_BOT_TOKEN: " BOT_TOKEN
    echo ""
    echo -e "  Masukkan ID Telegram kamu (angka):"
    echo -e "  (Dapatkan dari ${CYAN}@userinfobot${NC} di Telegram)"
    echo ""
    read -r -p "  TELEGRAM_OWNER_ID: " OWNER_ID
    echo ""

    cat > "${ENV_FILE}" <<EOF
TELEGRAM_BOT_TOKEN=${BOT_TOKEN}
TELEGRAM_OWNER_ID=${OWNER_ID}
EOF

    chmod 600 "${ENV_FILE}"
    success ".env berhasil dibuat"
fi

# ─── 7. Struktur direktori ────────────────────────────────────────────────────
section "7/8 — Membuat struktur direktori"

# Baca repos_dir dari config.yaml (parse sederhana via grep)
REPOS_DIR=$(grep -oP 'repos_dir:\s*"\K[^"]+' "${ASSISTANT_DIR}/config.yaml" 2>/dev/null || echo "${ASSISTANT_DIR}/repos")
repos_expanded=$(eval echo "${REPOS_DIR}")

# Buat direktori repos — bisa gagal jika di luar home (contoh: /mnt/...)
if ! mkdir -p "${repos_expanded}" 2>/dev/null; then
    echo ""
    echo -e "${YELLOW}  ╔══════════════════════════════════════════════════════════╗${NC}"
    echo -e "${YELLOW}  ║  Tidak bisa membuat ${repos_expanded}                   ║${NC}"
    echo -e "${YELLOW}  ║  Jalankan perintah berikut, lalu ulangi script:        ║${NC}"
    echo -e "${YELLOW}  ╚══════════════════════════════════════════════════════════╝${NC}"
    echo ""
    echo "    sudo mkdir -p \"${repos_expanded}\""
    echo "    sudo chown -R \$(whoami):\$(whoami) \"${repos_expanded%/*}\""
    echo ""
    exit 1
fi

mkdir -p "${ASSISTANT_DIR}/knowledge"
mkdir -p "${ASSISTANT_DIR}/plans"
mkdir -p "${ASSISTANT_DIR}/logs/messages"
mkdir -p "${ASSISTANT_DIR}/logs/errors"

success "Struktur direktori siap"

# ─── 8. Systemd service ───────────────────────────────────────────────────────
section "8/8 — Systemd service (24/7)"

if [[ -f "${SYSTEMD_DIR}/assistant.service" ]]; then
    warning "Systemd service sudah ada. Gunakan --force di script untuk overwrite?"
    info "Jalankan manual: sudo cp ${SERVICE_FILE} ${SYSTEMD_DIR}/"
else
    echo ""
    echo -e "  Apakah kamu ingin menginstall systemd service"
    echo -e "  agar bot berjalan 24/7 dan auto-start saat boot?"
    echo ""
    read -r -p "  Install systemd service? [Y/n] " RESP
    if [[ "${RESP:-y}" =~ ^[Yy]?$ ]]; then
        GENERATED_SERVICE="$(mktemp)"
        sed -e "s|__USER__|$(whoami)|g" -e "s|__ASSISTANT_DIR__|${ASSISTANT_DIR}|g" \
            "${SERVICE_FILE}" > "${GENERATED_SERVICE}"
        sudo cp "${GENERATED_SERVICE}" "${SYSTEMD_DIR}/assistant.service"
        rm -f "${GENERATED_SERVICE}"
        sudo systemctl daemon-reload
        sudo systemctl enable assistant
        echo ""
        success "Systemd service terinstall"
        echo ""
        echo -e "  ${CYAN}Perintah berguna:${NC}"
        echo "    sudo systemctl start assistant     # Mulai sekarang"
        echo "    sudo systemctl stop assistant      # Berhenti"
        echo "    sudo systemctl status assistant    # Cek status"
        echo "    journalctl -u assistant -f         # Lihat log"
    else
        warning "Systemd service tidak diinstall. Jalankan manual nanti."
    fi
fi

# ─── Final ─────────────────────────────────────────────────────────────────────
echo ""
echo -e "${CYAN}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║          Instalasi Selesai!                            ║${NC}"
echo -e "${CYAN}╚══════════════════════════════════════════════════════════╝${NC}"
echo ""

if [[ "${NEED_AUTH:-false}" == true ]]; then
    echo -e "  ${YELLOW}⚠️  opencode perlu diautentikasi dulu.${NC}"
    echo -e "  Jalankan: ${GREEN}opencode providers${NC}"
    echo ""
fi

if [[ "${NEED_ENV:-false}" == false ]]; then
    echo -e "  Untuk menjalankan bot:"
    echo -e "    ${GREEN}cd ~/assistant && .venv/bin/python main.py${NC}"
    echo ""
    echo -e "  Atau jika systemd service sudah terinstall:"
    echo -e "    ${GREEN}sudo systemctl start assistant${NC}"
fi

echo -e "  Untuk clone proyek dari Telegram:"
echo -e "    ${GREEN}/clone https://github.com/user/repo${NC}"
echo ""
echo -e "  Untuk bantuan: ${GREEN}/help${NC}"
echo ""
