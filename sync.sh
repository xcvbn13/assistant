#!/usr/bin/env bash
# =============================================================================
# sync.sh — Sinkronisasi plans/ dari Raspberry Pi ke laptop via Tailscale + rsync
#
# Cara pakai (dari laptop):
#   ./sync.sh            # tarik semua plans
#   ./sync.sh --push     # push changes dari laptop ke RPi (jika ada)
#
# Edit variabel di bawah sesuai konfigurasi kamu.
# =============================================================================

set -euo pipefail

# ─── Konfigurasi ──────────────────────────────────────────────────────────────
RPI_USER="raspberry_techno"              # Username SSH di Raspberry Pi
RPI_TAILSCALE_IP="100.x.x.x"            # GANTI dengan Tailscale IP RPi kamu
RPI_ASSISTANT_DIR="/home/${RPI_USER}/assistant"
LOCAL_ASSISTANT_DIR="${HOME}/assistant-sync"

# ─── Jalankan ─────────────────────────────────────────────────────────────────
MODE="${1:---pull}"

case "$MODE" in
    --pull)
        echo "📥 Menarik plans dari RPi (${RPI_USER}@${RPI_TAILSCALE_IP})..."
        rsync -avz --progress \
            "${RPI_USER}@${RPI_TAILSCALE_IP}:${RPI_ASSISTANT_DIR}/plans/" \
            "${LOCAL_ASSISTANT_DIR}/plans/"
        echo "✅ Sync selesai. Plans di: ${LOCAL_ASSISTANT_DIR}/plans/"
        ;;

    --push)
        echo "📤 Mendorong perubahan ke RPi..."
        rsync -avz --progress \
            "${LOCAL_ASSISTANT_DIR}/plans/" \
            "${RPI_USER}@${RPI_TAILSCALE_IP}:${RPI_ASSISTANT_DIR}/plans/"
        echo "✅ Push selesai."
        ;;

    --watch)
        echo "👀 Memantau perubahan di RPi (setiap 30 detik)..."
        while true; do
            rsync -avz \
                "${RPI_USER}@${RPI_TAILSCALE_IP}:${RPI_ASSISTANT_DIR}/plans/" \
                "${LOCAL_ASSISTANT_DIR}/plans/" \
                2>/dev/null
            sleep 30
        done
        ;;

    *)
        echo "Penggunaan: $0 [--pull|--push|--watch]"
        echo "  --pull   Tarik plans dari RPi (default)"
        echo "  --push   Dorong plans ke RPi"
        echo "  --watch  Pantau terus (auto-sync tiap 30 detik)"
        exit 1
        ;;
esac
