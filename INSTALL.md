# Instalasi Personal Assistant di Linux (termasuk Raspberry Pi)

## Prasyarat

- Raspberry Pi 4 atau 5 (RPi 3 bisa, tapi lambat untuk voice)
- Raspberry Pi OS 64-bit (Bookworm)
- Sudah terhubung internet
- Tailscale sudah terinstal dan login

---

## Langkah 1 — Install System Dependencies (di RPi)

```bash
sudo apt update && sudo apt install -y \
  python3 python3-venv python3-pip \
  git ffmpeg curl
```

---

## Langkah 2 — Install opencode CLI (di RPi)

```bash
curl -fsSL https://opencode.ai/install.sh | bash
```

Setelah instal, **konfigurasi provider DeepSeek**:

```bash
opencode providers
# Ikuti petunjuk untuk menambah provider DeepSeek
# Masukkan API key DeepSeek kamu
```

Verifikasi model tersedia:

```bash
opencode models deepseek
# Harus muncul deepseek-v4-pro (atau nama model yang kamu pakai)
```

> **Catatan:** Pastikan nama model di output `opencode models` **sama persis** dengan `llm.model` di `config.yaml`. Jika berbeda, sesuaikan di config.yaml.

---

## Langkah 3 — Push Proyek dari Laptop ke Git Repo

Di **laptop** kamu, proyek sudah ada. Push ke GitHub/GitLab:

```bash
cd /path/ke/assistant

# Init git (kalau belum)
git init
git checkout -b main

# PASTIKAN .env TIDAK IKUT TER-COMMIT (sudah ada di .gitignore)
git status          # .env HARUS tidak muncul

git add .
git commit -m "Initial: personal assistant bot"
git remote add origin https://github.com/<username>/<repo-name>.git
git push -u origin main
```

---

## Langkah 4 — Clone Proyek ke Raspberry Pi

Di **RPi**:

```bash
cd ~
git clone https://github.com/<username>/<repo-name>.git assistant
cd ~/assistant
```

---

## Langkah 5 — Buat Virtual Environment & Install Dependencies

```bash
cd ~/assistant
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

---

## Langkah 6 — Buat File .env

File `.env` tidak ikut ter-clone (ada di .gitignore). Buat manual di RPi:

```bash
nano ~/assistant/.env
```

Isi:

```
TELEGRAM_BOT_TOKEN=<token_bot_telegram>
TELEGRAM_OWNER_ID=<id_telegram_kamu>
```

Amankan permission:

```bash
chmod 600 ~/assistant/.env
```

---

## Langkah 7 — Setup Deploy Key untuk Repo Privat

`install.sh` sudah otomatis:
1. Generate SSH key (`~/.ssh/id_ed25519`)
2. Tambah host key GitHub & GitLab ke `known_hosts`

Jika repo bersifat privat, **tambahkan public key** ke GitHub/GitLab:

```
# Lihat public key (copy output-nya)
cat ~/.ssh/id_ed25519.pub
```

- **GitHub:** Masuk repo → Settings → Deploy Keys → Add deploy key
- **GitLab:** Masuk repo → Settings → Repository → Deploy Keys → Add

Setelah itu, clone via Telegram (`/clone <url>`) seharusnya berhasil.

---

## Langkah 8 — Clone Proyek yang Mau Di-scan

Clone proyek development kamu ke folder `repos/`. Pastikan menggunakan branch `development`:

```bash
mkdir -p ~/assistant/repos

# Contoh:
cd ~/assistant/repos
git clone https://github.com/<org>/project-a.git
cd project-a
git checkout development
```

Alternatif: nanti bisa clone lewat Telegram bot (`/clone <url>`).

---

## Langkah 9 — (Opsional) Setup Voice Transcription

```bash
.venv/bin/pip install faster-whisper
```

> **Catatan ARM:** Jika `faster-whisper` gagal kompilasi di RPi, set `stt.enabled: false` di `config.yaml` dan gunakan teks biasa.

---

## Langkah 10 — Uji Coba Manual

```bash
cd ~/assistant
.venv/bin/python main.py
```

Harus muncul log:

```
2026-06-27 12:00:00 [INFO] assistant: Memulai Asisten Pribadi...
2026-06-27 12:00:00 [INFO] assistant: Owner ID: 901062574
2026-06-27 12:00:00 [INFO] assistant: Model LLM: deepseek-v4-pro
2026-06-27 12:00:00 [INFO] assistant: Bot Telegram siap. Menunggu pesan...
```

Coba kirim `/start` dari Telegram. Kalau bot merespons → sukses.

`Ctrl+C` untuk berhenti.

---

## Langkah 11 — Install Systemd Service (24/7)

```bash
# Copy service file
sudo cp ~/assistant/assistant.service /etc/systemd/system/

# Reload systemd
sudo systemctl daemon-reload

# Enable auto-start saat boot
sudo systemctl enable assistant

# Mulai sekarang
sudo systemctl start assistant

# Cek status
sudo systemctl status assistant
```

Perintah berguna lainnya:

```bash
sudo systemctl stop assistant        # Berhenti
sudo systemctl restart assistant     # Restart
journalctl -u assistant -f           # Lihat log real-time
journalctl -u assistant -n 50        # 50 baris terakhir
```

---

## Langkah 12 — Setup Sinkronisasi Plans ke Laptop

Di **laptop** kamu:

### a) Cari Tailscale IP RPi

```bash
tailscale status
# Catat IP RPi, misal 100.123.45.67
```

### b) Edit sync.sh (di laptop)

```bash
nano /path/ke/assistant/sync.sh
```

Ganti:

```bash
RPI_TAILSCALE_IP="100.123.45.67"   # IP Tailscale RPi kamu
```

### c) Tarik plans

```bash
cd /path/ke/assistant
./sync.sh --pull
```

Atau auto-sync realtime (setiap 30 detik):

```bash
./sync.sh --watch
```

---

## Langkah 13 — Verifikasi End-to-End

| Tes | Cara | Hasil yang Diharapkan |
|-----|------|----------------------|
| Bot hidup | `/start` di Telegram | Bot balas dengan menu |
| Clone repo | `/clone https://github.com/user/repo` | Bot clone + scan + balas hasil |
| Scan manual | `/scan` di Telegram | Bot balas daftar knowledge yang digenerate |
| Task processing | Kirim teks "perbaiki bug login" | Bot balas ringkasan + file .md |
| Git poll | Tunggu 5 menit | Bot notifikasi jika ada perubahan di dev branch |
| Sync plans | `./sync.sh --pull` di laptop | Plans/ muncul di `~/assistant-sync/plans/` |
| Systemd | `sudo reboot` RPi | Bot auto-start tanpa login |

---

## Ringkasan File yang Perlu Diedit Manual

| File | Yang Diedit | Keterangan |
|------|------------|------------|
| `.env` | `TELEGRAM_BOT_TOKEN` | Token bot Telegram |
| `.env` | `TELEGRAM_OWNER_ID` | ID Telegram kamu (angka) |
| `config.yaml` | `llm.model` | Nama persis model di opencode |
| `config.yaml` | `llm.cost_limit` | Budget maksimal (default $8) |
| `config.yaml` | `git.target_branch` | Nama branch development |
| `config.yaml` | `stt.enabled` | `false` kalau tidak pakai voice |
| `sync.sh` (laptop) | `RPI_TAILSCALE_IP` | IP Tailscale RPi |

---

## Fitur Asisten Linux (Finansial + Server Ops)

### Konfigurasi `.env`
Salin dari `.env.example`, lalu sesuaikan. Variabel penting:

| Variabel | Default | Fungsi |
|---|---|---|
| `TIMEZONE` | `Asia/Jakarta` | Timezone jadwal morning call, nightly, laporan mingguan |
| `NIGHTLY_SCRAPE_START` / `NIGHTLY_SCRAPE_END` | `23:00` / `04:00` | Window scraping emiten malam |
| `NIGHTLY_AI_CLEAN` | `true` | Cleaning data mentah dengan agentic AI (fallback heuristik) |
| `MORNING_CALL_ENABLED` / `_HOUR` / `_MINUTE` | `true` / `8` / `0` | Saran teknikal + sentimen tiap pagi |
| `SECURITY_REPORT_DAY` / `_HOUR` / `_MINUTE` | `sunday` / `7` / `0` | Laporan keamanan mingguan (gambar tabel) |
| `SSL_DOMAINS` | kosong | Domain untuk SSL monitor (pisah koma) |
| `MONITOR_SERVICES` | `assistant,ssh,docker` | Unit systemd yang dipantau |
| `UPTIME_URLS` | kosong | URL HTTP yang dicek uptime-nya |

### Kebijakan Data Financial Intelligence Agent
- **On-demand (fresh, hanya saat diminta):** harga/quote terbaru, profil/fundamental terbaru, berita terbaru — lewat `/update <ticker>` atau tool `refresh_market_data`.
- **Nightly (23:00–04:00):** profil emiten, laporan fundamental, earnings, insider, kalender ekonomi, arsip berita + sentimen, dan harga historis. Data ini sudah siap dipakai untuk keputusan tanpa fetch publik.
- **Default tool/keputusan:** `stock_scanner`, `technical_analyzer`, `fundamental_analyzer`, `earnings_monitor`, `news_sentiment`, `insider_activity`, `portfolio_tracker`, `watchlist_alerts`, `economic_calendar`, `investment_research`, `morning_advice`.

### Command Telegram Baru
- Finansial: `/sinyal`, `/riset <kode>`, `/fundamental <kode>`, `/earnings [kode]`, `/sentimen [kode]`, `/insider [kode]`, `/kalender [hari]`, `/morning`, `/portfolio`, `/pantau cek`, `/update <kode>`
- Server: `/health`, `/docker`, `/logs`, `/services`, `/ssl`, `/uptime`, `/security [text]`
- Chat interaktif: kirim pesan biasa (bot pakai sesi riwayat + MCP tools); `/reset` hapus riwayat.

### MCP Server
`opencode.json` mendaftarkan `assistant-tools` (stdio) lewat `run_mcp.sh` → `mcp_server.py`.
Tools tersedia untuk 10 fitur finansial + `server_health`, `docker_manager`, `log_analyzer`,
`service_monitor`, `service_action`, `ssl_monitor`, `uptime_monitor`, `security_report`.

### Nightly manual
```bash
python3 -m assistant.finance.nightly --once --force
```
