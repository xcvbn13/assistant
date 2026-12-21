# Instalasi Linux Personal Assistant (Docker, tanpa venv)

Panduan deploy bot Telegram + Financial Intelligence Agent + server ops memakai Docker Compose. Tidak ada virtualenv; semua dependency terpasang di dalam image.

## Prasyarat

- Linux (x86_64 atau arm64/Raspberry Pi)
- Docker Engine + Docker Compose plugin (`docker compose version`)
- Git dan SSH key di host (untuk fitur `/clone`)
- Token bot Telegram dari `@BotFather`
- Owner ID Telegram dari `@userinfobot`

## Langkah 1 — Clone project

```bash
git clone git@github.com:xcvbn13/assistant.git ~/assistant
cd ~/assistant
```

## Langkah 2 — Buat `.env`

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

Isi minimal:

```env
TELEGRAM_BOT_TOKEN=token_dari_BotFather
TELEGRAM_OWNER_ID=id_telegram_anda
```

Variabel penting lain:

| Variabel | Default | Fungsi |
|---|---|---|
| `TIMEZONE` | `Asia/Jakarta` | Timezone jadwal bot |
| `NIGHTLY_SCRAPE_ENABLED` | `true` | Scraper emiten malam |
| `NIGHTLY_SCRAPE_START` / `NIGHTLY_SCRAPE_END` | `23:00` / `04:00` | Window scraping |
| `NIGHTLY_AI_CLEAN` | `true` | Cleaning data mentah dengan AI |
| `MORNING_CALL_ENABLED` / `_HOUR` / `_MINUTE` | `true` / `8` / `0` | Morning call |
| `SECURITY_REPORT_DAY` / `_HOUR` / `_MINUTE` | `sunday` / `7` / `0` | Laporan keamanan mingguan |
| `MONITOR_SERVICES` | `assistant,ssh,docker` | Service host dipantau |
| `DOCKER_ENABLED` | `true` | Docker Manager |
| `SSL_DOMAINS` | kosong (opsional) | Bukan syarat monitoring server |
| `UPTIME_URLS` | kosong (opsional) | Bukan syarat monitoring server |
| `LLM_MODEL` | dari `config.yaml` | Model OpenCode |

## Langkah 3 — OpenCode auth/config

Image sudah memasang OpenCode CLI. Compose me-mount config/auth dari host:

- `${HOME}/.config/opencode` → `/root/.config/opencode`
- `${HOME}/.local/share/opencode` → `/root/.local/share/opencode`

Jika belum terautentikasi di host:

```bash
docker compose run --rm assistant opencode auth login
```

Lalu pastikan `llm.model` di `config.yaml` ada di `opencode models`.

## Langkah 4 — Build dan jalankan

Cara manual:

```bash
docker compose build
docker compose up -d
docker compose logs -f assistant
```

Atau lewat installer interaktif:

```bash
./install.sh
```

Opsi installer:

```bash
./install.sh --skip-build   # container sudah dibuild
./install.sh --systemd      # tambah wrapper systemd opsional (butuh sudo)
```

`install.sh` hanya butuh Docker; tidak membuat `.venv` dan tidak install Python di host.

## Langkah 5 — Verifikasi

```bash
docker compose ps
docker compose logs --tail=100 assistant
```

Di Telegram:

- `/start` — bot membalas menu
- `/health` — cek server health
- `/riset BBCA` — cek data lokal
- `/update BBCA` — refresh on-demand dari publik
- `/security text` — laporan keamanan teks

Cek MCP di host/container:

```bash
docker compose run --rm assistant bash -lc "opencode mcp list"
# harus muncul: assistant-tools connected
```

## Volume & Permission

`docker-compose.yml` memakai:

| Mount | Fungsi |
|---|---|
| `./data:/data` | SQLite (`stock.db`), logs, plans, knowledge, repos |
| `./config.yaml:/app/config.yaml` | Config yang bisa diubah `/model` dan `/variant` |
| `/var/run/docker.sock:/var/run/docker.sock` | Docker Manager |
| `/:/host:ro`, `/proc:/host/proc:ro`, `/sys:/host/sys:ro` | Monitoring resource host (CPU/RAM/disk/suhu/uptime) |
| `/var/log:/var/log:ro` | Log analyzer + laporan keamanan (`auth.log`, `btmp`) |
| `${HOME}/.config/opencode` | Config provider OpenCode |
| `${HOME}/.local/share/opencode` | Auth/session OpenCode |
| `${HOME}/.ssh:/root/.ssh:ro` | SSH key untuk `/clone` |

Container berjalan sebagai root agar bisa membaca `/var/log/auth.log`, `/var/log/btmp`, dan Docker socket. Batasi akses host sesuai kebutuhan.

Monitoring server (health, disk, log, laporan keamanan mingguan) mengacu ke server host tempat assistant di-install. Report dikirim otomatis ke Telegram dan bisa diminta lewat command Telegram (`/health`, `/security`, `/logs`). Domain/SSL dan URL check hanya opsional.

Catatan:

- Service monitor systemd terbatas di dalam container karena tidak mengakses systemd host.
- Jika config OpenCode host memakai path plugin absolut, sesuaikan config tersebut agar cocok di dalam container.
- `.env` tidak ikut git dan permission-nya `600`.

## Operasional Harian

```bash
docker compose restart assistant       # restart bot
docker compose down                     # stop
docker compose up -d --build            # rebuild setelah update kode
docker compose logs -f assistant        # lihat log
docker compose exec assistant python3 -m assistant.finance.nightly --once --force
docker compose run --rm --entrypoint bash assistant -c "python3 test_features.py"
```

Update kode:

```bash
git pull
docker compose up -d --build
```

## Fitur & Command

Lihat [`README.md`](README.md) untuk daftar fitur, command Telegram, MCP tools, dan kebijakan data finansial. Registry emiten IDX disimpan di tabel `tickers` (seed awal otomatis); tambah emiten lewat `/emiten tambah KODE [nama]` atau MCP `add_idx_ticker`.

## Troubleshooting

- **Container langsung exit** — cek `docker compose logs assistant`; biasanya `TELEGRAM_BOT_TOKEN` atau `TELEGRAM_OWNER_ID` kosong.
- **AI tidak merespons** — jalankan `docker compose run --rm assistant opencode auth login`, cek nama model di `config.yaml`.
- **Laporan keamanan kosong** — pastikan `/var/log` host ter-mount dan berisi `auth.log`/`secure`/`btmp`.
- **`/docker` gagal** — pastikan `/var/run/docker.sock` ter-mount dan daemon Docker host berjalan.
- **`/clone` gagal SSH** — pastikan `~/.ssh/id_ed25519` ada di host dan public key terdaftar di GitHub/GitLab.
