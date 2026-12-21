# Linux Personal Assistant

Asisten pribadi untuk lingkungan Linux (termasuk Raspberry Pi) yang berjalan 24/7 lewat Telegram. Bot ini menggabungkan chat interaktif berbasis AI, Financial Intelligence Agent untuk saham IDX, monitoring dan operasi server, scraping emiten malam hari, serta MCP server agar pemakaian token LLM tetap hemat.

## Fitur

- **Telegram interactive chat** — pesan teks/voice, memori percakapan, akses tools MCP, `/reset` untuk hapus riwayat.
- **Financial Intelligence Agent** — stock scanner, earnings monitor, fundamental analyzer, technical analyzer, news sentiment, insider activity, portfolio tracker, watchlist alert, economic calendar, investment research, dan morning advice.
- **Morning call 08:00** — saran teknikal + sentimen dari data lokal (tidak fetch publik saat keputusan).
- **Nightly emiten scraper** — default `23:00–04:00`, config di `.env`, scraping profil/fundamental/earnings/insider/kalender/berita + cleaning agentic AI (fallback heuristik).
- **Laporan keamanan mingguan** — parsing `auth.log`/`secure`/`journalctl` + `btmp`, output tabel PNG (fallback teks), default Minggu `07:00`.
- **Server operations** — server health, Docker manager, log analyzer, service monitor, SSL monitor, uptime monitor.
- **MCP server (`assistant-tools`)** — 21 tools via stdio untuk dipakai OpenCode/LLM.
- **Dev tools** — clone repo, scan project knowledge, cek perubahan git, ganti model/variant OpenCode.

## Arsitektur

```text
main.py                  # entrypoint bot Telegram
mcp_server.py            # wrapper entrypoint MCP
run_mcp.sh               # launcher MCP untuk OpenCode
Dockerfile               # image Python + ffmpeg + Docker CLI + OpenCode CLI
docker-compose.yml       # service assistant + volume data/log/config
assistant/
  config.py              # loader .env + config.yaml
  ai.py                  # wrapper OpenCode (run_opencode/open_session)
  db.py                  # SQLite schema + query + db.session(config)
  finance/               # feed, news, technical, portfolio, nightly, intelligence, formatters
  ops/                   # server (logic), formatters, security report
  dev/                   # scanner, git, thinker
  bot/                   # app, helpers, jobs, chat_memory, handlers/{chat,dev,finance,server}
  mcp/                   # server (JSON-RPC stdio) + tools (registry ToolSpec)
```

Prinsip utama:

- Konfigurasi di-inject lewat `app.bot_data["config"]`; handler/job mengambil `get_config(context)`.
- Semua akses DB memakai `with db.session(config) as conn:` (auto commit/rollback, schema init sekali).
- Logic dipisah dari formatter presentasi.
- Tool MCP didaftarkan di registry `assistant/mcp/tools.py`, bukan if-chain.

## Quick Start (Docker, tanpa venv)

Prasyarat: Docker Engine + Docker Compose plugin.

```bash
git clone git@github.com:xcvbn13/assistant.git ~/assistant
cd ~/assistant

cp .env.example .env
chmod 600 .env
nano .env   # isi TELEGRAM_BOT_TOKEN dan TELEGRAM_OWNER_ID

docker compose build
docker compose up -d
docker compose logs -f assistant
```

Jika OpenCode belum terautentikasi di host/container:

```bash
docker compose run --rm assistant opencode auth login
```

Atau pakai installer interaktif:

```bash
./install.sh            # build + up Docker Compose
./install.sh --systemd  # tambah systemd wrapper opsional
```

Detail langkah instalasi lengkap ada di [`INSTALL.md`](INSTALL.md).

## Konfigurasi `.env`

Minimal:

```env
TELEGRAM_BOT_TOKEN=token_dari_BotFather
TELEGRAM_OWNER_ID=id_telegram_anda
```

Variabel penting lain:

| Variabel | Default | Fungsi |
|---|---|---|
| `TIMEZONE` | `Asia/Jakarta` | Timezone jadwal bot |
| `STOCK_DB_PATH` | dari `config.yaml` | Lokasi SQLite saham |
| `NIGHTLY_SCRAPE_ENABLED` | `true` | Aktifkan scraper malam |
| `NIGHTLY_SCRAPE_START` / `NIGHTLY_SCRAPE_END` | `23:00` / `04:00` | Window scraping |
| `NIGHTLY_AI_CLEAN` | `true` | Cleaning data pakai AI |
| `MORNING_CALL_ENABLED` / `_HOUR` / `_MINUTE` | `true` / `8` / `0` | Jadwal morning call |
| `ALERT_CHECK_ENABLED` / `_INTERVAL_MINUTES` | `true` / `60` | Cek watchlist alert |
| `SECURITY_REPORT_ENABLED` | `true` | Laporan keamanan mingguan |
| `SECURITY_REPORT_DAY` / `_HOUR` / `_MINUTE` | `sunday` / `7` / `0` | Jadwal laporan |
| `DOCKER_ENABLED` | `true` | Docker Manager |
| `MONITOR_SERVICES` | `assistant,ssh,docker` | Service host dipantau (butuh akses systemd host) |
| `SSL_DOMAINS` | kosong (opsional) | Cek sertifikat domain, bukan syarat monitoring server |
| `UPTIME_URLS` | kosong (opsional) | Cek HTTP URL eksternal |
| `LLM_MODEL` | dari `config.yaml` | Model OpenCode |

Token Telegram dari `@BotFather`, owner ID dari `@userinfobot`.

## Command Telegram

**Finansial**

- `/saham <kode> [pro]` — analisis teknikal + AI
- `/sinyal` — screening saham
- `/riset <kode>` — investment thesis dari data lokal
- `/fundamental <kode>` — analisis fundamental
- `/earnings [kode]` — earnings monitor
- `/sentimen [kode]` — sentimen berita
- `/insider [kode]` — transaksi insider
- `/kalender [hari]` — kalender ekonomi
- `/morning` — morning call manual
- `/portfolio` — ringkasan; `tambah`, `jual`, `refresh`
- `/pantau` — watchlist; `tambah`, `hapus`, `cek`
- `/berita [ticker]`, `/update [ticker]`, `/corpact`

**Server**

- `/health`, `/docker`, `/logs`, `/services`, `/ssl`, `/uptime`, `/security [text]`

**Bot & Dev**

- `/start`, `/help`, `/reset`
- `/clone`, `/scan`, `/status`, `/whats_new`
- `/models`, `/model`, `/variant`, `/bot_stats`
- `/prompt_on`, `/prompt_off`

## Kebijakan Data Finansial

- **On-demand (fresh, hanya saat diminta):** harga terbaru, profil/fundamental terbaru, berita terbaru — lewat `/update <ticker>` atau MCP tool `refresh_market_data`.
- **Nightly (23:00–04:00):** profil emiten, fundamental, earnings, insider, kalender ekonomi, arsip berita + sentimen, harga historis untuk semua emiten di registry DB (`tickers`). Daftar awal di-seed otomatis dari `assistant/finance/tickers.py`; emiten baru bisa ditambah lewat `/emiten tambah <kode>` atau function `add_ticker()` / MCP `add_idx_ticker`.

## MCP Server

`opencode.json` mendaftarkan MCP lokal `assistant-tools` lewat `run_mcp.sh` → `python -m assistant.mcp.server`.

Tools: 10 fitur finansial + `morning_advice`, `refresh_market_data`, `list_idx_tickers`, `add_idx_ticker`, `remove_idx_ticker`, `server_health`, `docker_manager`, `log_analyzer`, `service_monitor`, `service_action`, `ssl_monitor`, `uptime_monitor`, `security_report`, `watchlist_status`.

Cek koneksi:

```bash
opencode mcp list
```

## Nightly Manual

```bash
docker compose exec assistant python3 -m assistant.finance.nightly --once --force
```

## Testing

```bash
docker compose run --rm --entrypoint bash assistant -c "python3 test_features.py"
```

`test_features.py` memakai SQLite sementara dan data sintetis; tidak butuh Telegram atau jaringan.

## Catatan Deploy Docker

- Image memakai system Python (tanpa venv), sudah berisi `ffmpeg`, Docker CLI, dan OpenCode CLI.
- Data persisten ada di `./data` (SQLite, logs, plans, knowledge, repos); `config.yaml` di-mount dari host agar perubahan `/model` tersimpan.
- Docker socket host di-mount ke container untuk fitur Docker Manager.
- Monitoring server membaca resource host lewat mount read-only `/:/host`, `/proc:/host/proc`, `/sys:/host/sys`, dan `/var/log:/var/log:ro`; laporan keamanan mingguan dan `/security` dikirim/diminta lewat Telegram tanpa butuh domain. Container berjalan sebagai root agar bisa membaca log host dan Docker socket.
- Config/auth OpenCode host di-mount ke `/root/.config/opencode` dan `/root/.local/share/opencode`.
- SSH key host di-mount read-only ke `/root/.ssh` untuk fitur `/clone`.
- Service monitor systemd mungkin terbatas di dalam container (tidak ada akses systemd host).
- `assistant.service` adalah wrapper opsional `docker compose up -d`; Docker `restart: unless-stopped` sudah auto-start saat boot.
- `.env` tidak ikut git (`.gitignore`).
