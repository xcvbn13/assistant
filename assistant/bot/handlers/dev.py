"""Dev & bot management commands: git clone, project scan, model config, prompt toggles."""

import asyncio
import logging
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from telegram import Update
from telegram.ext import ContextTypes

from assistant.ai import OPENCODE
from assistant.bot.helpers import (
    build_bot_stats, get_config, log_error, log_message,
    set_prompt_state,
)
from assistant.config import BASE_DIR
from assistant.dev.git import check_all_repos, clone_repo
from assistant.dev.scanner import scan_all_projects, scan_project

logger = logging.getLogger(__name__)


async def cmd_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    repos_dir = Path(cfg["paths"]["repos_dir"]).expanduser()
    knowledge_dir = Path(cfg["paths"]["knowledge_dir"]).expanduser()

    if context.args:
        name = context.args[0]
        project_path = repos_dir / name
        if not project_path.is_dir():
            await update.message.reply_text(f"❌ Proyek `{name}` tidak ditemukan di `{repos_dir}`")
            return
        msg = await update.message.reply_text(f"🔍 Memindai **{name}**...")
        result = await asyncio.to_thread(scan_project, name, project_path, knowledge_dir / name, cfg)
        try:
            await msg.edit_text(result)
        except Exception:
            await update.message.reply_text(result)
        return

    msg = await update.message.reply_text("🔍 Memindai semua proyek...")
    results = await asyncio.to_thread(scan_all_projects, cfg)
    text = "**Hasil Pemindaian:**\n\n" + "\n".join(results)
    try:
        await msg.edit_text(text)
    except Exception:
        await update.message.reply_text(text)


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    msg = await update.message.reply_text("📡 Memeriksa status repositori...")
    results = await check_all_repos(cfg)
    if results:
        text = "**Status Repositori:**\n\n" + "\n\n".join(results)
    else:
        text = "✅ Tidak ada perubahan di semua repositori."
    try:
        await msg.edit_text(text)
    except Exception:
        await update.message.reply_text(text)


async def handle_clone(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str, target_branch: str | None = None):
    cfg = get_config(context)
    msg = url
    if target_branch:
        msg += f"\nbranch: `{target_branch}`"
    status_msg = await update.message.reply_text(f"📦 Meng-clone...\n`{msg}`")
    try:
        result = await clone_repo(url, cfg, target_branch)
    except Exception as e:
        log_error(cfg, "clone", e)
        result = f"❌ Gagal clone:\n```\n{e}\n```"
    try:
        await status_msg.edit_text(result)
    except Exception:
        await update.message.reply_text(result)
    log_message(cfg, update, task=f"[clone] {url}", response=result)


async def cmd_clone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "Penggunaan: `/clone <url> [branch]`\n"
            "Contoh:\n"
            "  `/clone https://github.com/user/repo.git`\n"
            "  `/clone git@github.com:user/repo.git main`\n"
            "  `/clone https://github.com/user/repo.git --branch develop`\n\n"
            "Atau kirim pesan biasa:\n"
            "\"clone repo dari link https://github.com/user/repo main\""
        )
        return
    url = context.args[0]
    branch = None
    if "--branch" in context.args or "-b" in context.args:
        try:
            idx = context.args.index("--branch") if "--branch" in context.args else context.args.index("-b")
            branch = context.args[idx + 1]
        except (ValueError, IndexError):
            pass
    elif len(context.args) >= 2:
        branch = context.args[1]

    await handle_clone(update, context, url, branch)


async def cmd_prompt_on(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    set_prompt_state(cfg, True)
    await update.message.reply_text("🟢 **Prompt diaktifkan.**\nBot akan memproses pesan teks dan voice note.")


async def cmd_prompt_off(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    set_prompt_state(cfg, False)
    stats = build_bot_stats(cfg)
    await update.message.reply_text("🔴 **Prompt dinonaktifkan.**\n\n" + stats)


async def cmd_bot_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    stats = build_bot_stats(cfg)
    await update.message.reply_text(stats)


async def cmd_whats_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    msg = await update.message.reply_text("📡 Memeriksa perubahan...")
    results = await check_all_repos(cfg)
    if results:
        text = "📡 **Yang Baru:**\n\n" + "\n\n".join(results)
    else:
        text = "✅ Tidak ada perubahan di semua repositori."
    try:
        await msg.edit_text(text)
    except Exception:
        await update.message.reply_text(text)


def _split_variant(name: str) -> tuple[str, str]:
    """Pisahkan base family dan variant suffix."""
    for suffix in ["-flash", "-free", "-pro", "-code", "-plus", "-max", "-ultra"]:
        if name.endswith(suffix):
            return name[: -len(suffix)], suffix.lstrip("-")
    return name, ""


def _group_models(models: list[str]) -> list[tuple[str, list[str]]]:
    """Kelompokkan model berdasarkan family."""
    groups = defaultdict(list)
    for m in models:
        base, _variant = _split_variant(m)
        groups[base].append(m)
    result = []
    for base in sorted(groups):
        result.append((base, sorted(groups[base])))
    return result


async def cmd_models(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    try:
        result = subprocess.run(
            [OPENCODE, "models"], capture_output=True, text=True, timeout=10,
        )
        models = [m.strip() for m in result.stdout.strip().split("\n") if m.strip()]
    except Exception:
        await update.message.reply_text("❌ Gagal mengambil daftar model.")
        return

    if not models:
        await update.message.reply_text("⚠️ Tidak ada model tersedia.")
        return

    current = cfg["llm"]["model"]
    lines = ["**Model Tersedia:**"]
    for base, variants in _group_models(models):
        short_name = base.split("/")[-1] if "/" in base else base
        if len(variants) == 1:
            m = variants[0]
            marker = " ⬅️" if m == current else ""
            lines.append(f"• `{short_name}`{marker}")
        else:
            active_variant = ""
            for v in sorted(variants):
                marker = " ⬅️" if v == current else ""
                variant_name = _split_variant(v)[1]
                if marker:
                    active_variant = variant_name
                lines.append(f"  - `{variant_name}`{marker}")
            header = f"• `{short_name}`"
            if active_variant:
                header += f" → `{active_variant}`"
            lines.insert(-len(variants), header)

    lines.append(f"\nGunakan `/model <nama>` untuk ganti.")
    lines.append(f"Contoh: `/model deepseek-v4-pro`")
    await update.message.reply_text("\n".join(lines))


def _match_model(user_input: str, models: list[str]) -> str | None:
    """Cocokkan input user (bisa partial) ke nama model lengkap."""
    inp = user_input.lower()
    for m in models:
        if m.lower() == inp:
            return m
    ends_with = [m for m in models if m.lower().endswith(inp)]
    if len(ends_with) == 1:
        return ends_with[0]
    if len(ends_with) > 1:
        paid = [m for m in ends_with if "opencode-go/" in m.lower()]
        if len(paid) == 1:
            return paid[0]
    contains = [m for m in models if inp in m.lower()]
    if len(contains) == 1:
        return contains[0]
    if len(contains) > 1:
        paid = [m for m in contains if "opencode-go/" in m.lower()]
        if len(paid) == 1:
            return paid[0]
    return None


async def cmd_model(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    current = cfg["llm"]["model"]

    if not context.args:
        variant = cfg["llm"].get("variant") or "default"
        await update.message.reply_text(
            f"🔄 Model saat ini: `{current}`\n"
            f"🔧 Variant: `{variant}`\n\n"
            f"Gunakan `/model <nama>` untuk mengganti.\n"
            f"Bisa pakai nama pendek: `/model deepseek-v4-pro`\n"
            f"Lihat daftar model: `/models`"
        )
        return

    user_input = context.args[0]

    try:
        result = subprocess.run(
            [OPENCODE, "models"], capture_output=True, text=True, timeout=10,
        )
        models = [m.strip() for m in result.stdout.strip().split("\n") if m.strip()]
    except Exception:
        await update.message.reply_text("❌ Gagal memvalidasi model.")
        return

    matched = _match_model(user_input, models)
    if not matched:
        await update.message.reply_text(
            f"❌ Model `{user_input}` tidak ditemukan.\n"
            f"Gunakan `/models` untuk lihat daftar."
        )
        return

    new_model = matched

    config_path = BASE_DIR / "config.yaml"
    try:
        content = config_path.read_text(encoding="utf-8")
        content = re.sub(r'^(  model: ).*$', f'  model: "{new_model}"', content, flags=re.MULTILINE)
        config_path.write_text(content, encoding="utf-8")
    except Exception as e:
        await update.message.reply_text(f"❌ Gagal menyimpan config: {e}")
        return

    cfg["llm"]["model"] = new_model
    await update.message.reply_text(
        f"✅ Model diubah:\n`{current}` → `{new_model}`\n\n"
        f"Efektif untuk scan/thinker berikutnya."
    )


async def cmd_variant(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = get_config(context)
    current = cfg["llm"].get("variant") or "default"

    if not context.args:
        await update.message.reply_text(
            f"🔧 Variant saat ini: `{current}`\n\n"
            f"Gunakan `/variant <level>` untuk mengganti.\n"
            f"Level: `default`, `low`, `medium`, `high`, `max`\n\n"
            f"Semakin tinggi, reasoning makin dalam (cost & latency bertambah)."
        )
        return

    level = context.args[0].lower()
    valid = {"default", "low", "medium", "high", "max"}
    if level not in valid:
        await update.message.reply_text(
            f"❌ Level `{level}` tidak valid.\n"
            f"Gunakan: `default`, `low`, `medium`, `high`, `max`"
        )
        return

    new_value = None if level == "default" else level
    config_path = BASE_DIR / "config.yaml"
    try:
        content = config_path.read_text(encoding="utf-8")
        if new_value:
            content = re.sub(r'^(  variant: ).*$', f'  variant: "{new_value}"', content, flags=re.MULTILINE)
        else:
            content = re.sub(r'^(  variant: ).*$', '  variant: null', content, flags=re.MULTILINE)
        config_path.write_text(content, encoding="utf-8")
    except Exception as e:
        await update.message.reply_text(f"❌ Gagal menyimpan config: {e}")
        return

    cfg["llm"]["variant"] = new_value
    await update.message.reply_text(
        f"✅ Variant diubah:\n`{current}` → `{level}`\n\n"
        f"Efektif untuk scan/thinker berikutnya."
    )
