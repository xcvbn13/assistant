"""AI analysis via OpenCode: prompt builder, model router, LLM call."""

import asyncio
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_OPENCODE = (
    shutil.which("opencode")
    or shutil.which("opencode", path=str(Path("~/.opencode/bin").expanduser()))
    or "opencode"
)

FLASH_MODEL = "opencode-go/deepseek-v4-flash"
PRO_MODEL = "opencode-go/deepseek-v4-pro"

STOCK_ANALYSIS_PROMPT = """Anda adalah AI Analyst profesional untuk pasar saham Indonesia (IDX).

## Data Teknikal {ticker} (per {date})
- Nama: {name} | Sektor: {sector} | Industri: {industry}
- Harga: {close} | Perubahan: {change_pct}
- Open: {open_price} | High: {high} | Low: {low}
- Volume: {volume} ({vol_ratio}x rata-rata)
- Market Cap: {market_cap} | PER: {pe_ratio} | PBV: {pb_ratio}
- Beta: {beta} | 52w Range: {w52_range}

## Indikator Teknikal
- MA5: {ma5} | MA10: {ma10} | MA20: {ma20} | MA50: {ma50} | MA200: {ma200}
- RSI (14): {rsi} | Stoch K: {stoch_k} | Stoch D: {stoch_d}
- MACD: {macd} | Signal: {macd_signal} | Histogram: {macd_histogram}
- BB Middle: {bb_middle} | BB Upper: {bb_upper} | BB Lower: {bb_lower}
- ATR (14): {atr}

## Sinyal Terdeteksi
{signals_text}

## Rangkuman Skor
- Buy Signals: {buy_signals} (strength: {buy_strength}) | Sell Signals: {sell_signals} (strength: {sell_strength})
- Buy Score: {buy_pct}% | Verdict Teknikal: {verdict}

## Berita Terkait
{news_text}

## Tugas
Berdasarkan data di atas, berikan ANALISIS SINGKAT dalam Bahasa Indonesia:

1. **Sentimen Pasar**: 1-2 kalimat
2. **Level Kunci**: Support & resistance terdekat
3. **Rekomendasi**: BUY / SELL / HOLD + alasan 1-2 kalimat
4. **Risiko**: 1 risiko utama

Format: Gunakan bullet points, ringkas (maks 15 baris). JANGAN gunakan tools."""


SCREEN_PROMPT = """Anda adalah AI screening saham Indonesia (IDX). Evaluasi daftar saham berikut.

## Hasil Screening Teknikal:
{screen_results}

## Tugas:
Dari daftar di atas, pilih **5 saham terbaik untuk BUY** dan **3 saham terbaik untuk SELL** berdasarkan data teknikal.
Untuk setiap saham, beri alasan 1 kalimat.

Format:
### Top 5 BUY
- **BBCA** (score: 85%) — alasan singkat
...

### Top 3 SELL
- **XXXX** (score: 20%) — alasan singkat
...

JANGAN gunakan tools. Bahasa Indonesia."""


NEWS_DIGEST_PROMPT = """Anda adalah AI analis berita pasar saham Indonesia.

## Berita Terkini:
{news_text}

## Data Pasar:
{market_summary}

## Tugas:
Buat ringkasan pasar harian (daily digest) dalam Bahasa Indonesia:
1. **Sentimen Hari Ini**: 2 kalimat
2. **Berita Penting**: 3-5 poin utama yang mempengaruhi pasar
3. **Saham Highlight**: 3 saham yang jadi sorotan + alasannya
4. **Outlook Besok**: Prediksi singkat

Format Markdown ringkas. JANGAN gunakan tools."""


def _fmt_num(val, fmt_spec=None, default="N/A"):
    if val is None:
        return default
    if isinstance(val, float):
        if val != val:
            return default
        if fmt_spec:
            return f"{val:{fmt_spec}}"
        return f"{val:.2f}" if abs(val) < 100 else f"{val:,.0f}"
    if isinstance(val, int):
        if fmt_spec and 'f' in fmt_spec:
            return f"{float(val):{fmt_spec}}"
        if fmt_spec:
            return f"{val:{fmt_spec}}"
        return f"{val:,}"
    try:
        if fmt_spec:
            return f"{float(val):{fmt_spec}}"
        return str(val)
    except (ValueError, TypeError):
        return str(val) if val is not None else default


def _build_analysis_prompt(ticker: str, indicators: dict, signals: list[dict],
                           score: dict, info: dict, news: list[dict]) -> str:
    signals_text = "\n".join(
        f"- [{s['direction']}] {s['type']}: {s['detail']} ({s['strength']})"
        for s in signals
    ) if signals else "- Tidak ada sinyal signifikan"

    news_text = "\n".join(
        f"- [{n.get('source', '')}] {n.get('title', '')}"
        for n in (news or [])[:5]
    ) if news else "- Tidak ada berita terkait"

    market_cap = info.get("market_cap")
    if market_cap and market_cap > 0:
        if market_cap >= 1e12:
            market_cap = f"Rp {market_cap/1e12:.1f}T"
        elif market_cap >= 1e9:
            market_cap = f"Rp {market_cap/1e9:.1f}M"
        else:
            market_cap = f"Rp {market_cap:,.0f}"
    else:
        market_cap = "N/A"

    w52_high = info.get("52w_high")
    w52_low = info.get("52w_low")

    return STOCK_ANALYSIS_PROMPT.format(
        ticker=ticker.upper(),
        date=indicators.get("date", "N/A"),
        name=info.get("name", ticker),
        sector=info.get("sector", "N/A"),
        industry=info.get("industry", "N/A"),
        close=_fmt_num(indicators.get("close"), ",.0f"),
        change_pct=_fmt_num(indicators.get("change_pct"), "+.2f"),
        open_price=_fmt_num(indicators.get("open"), ",.0f"),
        high=_fmt_num(indicators.get("high"), ",.0f"),
        low=_fmt_num(indicators.get("low"), ",.0f"),
        volume=_fmt_num(indicators.get("volume"), ","),
        vol_ratio=_fmt_num(indicators.get("volume_ratio"), ".1f"),
        market_cap=market_cap,
        pe_ratio=_fmt_num(info.get("pe_ratio")),
        pb_ratio=_fmt_num(info.get("pb_ratio")),
        beta=_fmt_num(info.get("beta")),
        w52_range=f"{_fmt_num(w52_low, ',.0f')} - {_fmt_num(w52_high, ',.0f')}"
                  if w52_low or w52_high else "N/A",
        ma5=_fmt_num(indicators.get("ma5"), ",.0f"),
        ma10=_fmt_num(indicators.get("ma10"), ",.0f"),
        ma20=_fmt_num(indicators.get("ma20"), ",.0f"),
        ma50=_fmt_num(indicators.get("ma50"), ",.0f"),
        ma200=_fmt_num(indicators.get("ma200"), ",.0f"),
        rsi=_fmt_num(indicators.get("rsi"), ".1f", "50"),
        stoch_k=_fmt_num(indicators.get("stoch_k"), ".1f", "50"),
        stoch_d=_fmt_num(indicators.get("stoch_d"), ".1f", "50"),
        macd=_fmt_num(indicators.get("macd"), ".2f", "0"),
        macd_signal=_fmt_num(indicators.get("macd_signal"), ".2f", "0"),
        macd_histogram=_fmt_num(indicators.get("macd_histogram"), ".2f", "0"),
        bb_middle=_fmt_num(indicators.get("bb_middle"), ",.0f"),
        bb_upper=_fmt_num(indicators.get("bb_upper"), ",.0f"),
        bb_lower=_fmt_num(indicators.get("bb_lower"), ",.0f"),
        atr=_fmt_num(indicators.get("atr"), ".2f", "0"),
        signals_text=signals_text,
        buy_signals=score.get("buy_signals", 0),
        sell_signals=score.get("sell_signals", 0),
        buy_strength=_fmt_num(score.get("buy_strength"), ".0f", "0"),
        sell_strength=_fmt_num(score.get("sell_strength"), ".0f", "0"),
        buy_pct=_fmt_num(score.get("buy_pct"), ".1f", "50"),
        verdict=score.get("verdict", "HOLD"),
        news_text=news_text,
    )


def _run_opencode(prompt: str, model: str = FLASH_MODEL,
                  variant: Optional[str] = None,
                  timeout: int = 120) -> Optional[str]:
    cmd = [_OPENCODE, "run", "-m", model, "--format", "json"]
    if variant:
        cmd += ["--variant", variant]
    cmd.append(prompt)

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        logger.error("OpenCode timeout (%ds)", timeout)
        return None
    except FileNotFoundError:
        logger.error("OpenCode CLI tidak ditemukan")
        return None

    if result.returncode != 0:
        err = result.stderr[-300:] if result.stderr else "Unknown"
        logger.error("OpenCode error: %s", err)
        return None

    parts = []
    for line in result.stdout.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = event.get("type", "")
        if etype in ("text", "assistant"):
            content = ""
            if etype == "text":
                part = event.get("part", {})
                if part.get("type") == "text":
                    content = part.get("text", "")
            else:
                msg = event.get("message", {})
                if not msg.get("thinking", False):
                    content = msg.get("content", "")
            if content:
                parts.append(content)
    return "".join(parts).strip()


def analyze_stock(ticker: str, indicators: dict, signals: list[dict],
                  score: dict, info: dict, news: list[dict],
                  use_pro: bool = False) -> Optional[str]:
    prompt = _build_analysis_prompt(ticker, indicators, signals, score, info, news)
    model = PRO_MODEL if use_pro else FLASH_MODEL
    timeout = 180 if use_pro else 120
    return _run_opencode(prompt, model=model, timeout=timeout)


def screen_with_ai(screen_results: list[dict], use_pro: bool = False) -> Optional[str]:
    if not screen_results:
        return None
    lines = []
    for r in screen_results[:30]:
        line = f"- **{r['ticker']}** | Harga: {r['close']:,.0f} | Chg: {r['change_pct'] or 0:+.2f}% | "
        line += f"Buy: {r['buy_pct']:.1f}% | {r['verdict']} | "
        line += f"Sinyal: {r['buy_signals']}B/{r['sell_signals']}S"
        lines.append(line)
    prompt = SCREEN_PROMPT.format(screen_results="\n".join(lines))
    model = PRO_MODEL if use_pro else FLASH_MODEL
    timeout = 180 if use_pro else 120
    return _run_opencode(prompt, model=model, timeout=timeout)


def generate_daily_digest(news: list[dict], market_summary: str,
                          use_pro: bool = False) -> Optional[str]:
    news_text = "\n".join(
        f"- [{n.get('source', '')}] {n.get('title', '')}"
        for n in (news or [])[:20]
    )
    prompt = NEWS_DIGEST_PROMPT.format(news_text=news_text, market_summary=market_summary)
    model = PRO_MODEL if use_pro else FLASH_MODEL
    timeout = 180 if use_pro else 120
    return _run_opencode(prompt, model=model, timeout=timeout)
