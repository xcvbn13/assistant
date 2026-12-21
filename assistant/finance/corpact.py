"""Corporate Action Monitor — deteksi & analisis via RSS berita + keyword filter."""

import logging
import re
from typing import Optional

from assistant import db
from assistant.finance import news as newsmod

logger = logging.getLogger(__name__)

TICKER_RE = re.compile(r"\b([A-Z]{4})\b")

CORP_ACTION_KEYWORDS = {
    "RIGHT ISSUE": ["rights issue", "right issue", "hak memesan efek terlebih dahulu", "hmetd", "penambahan modal dengan hmetd", "pmhmetd", "put i", "put ii", "put iii", "put iv", "put v"],
    "STOCK SPLIT": ["stock split", "pemecahan saham", "pemecahan nilai nominal"],
    "REVERSE SPLIT": ["reverse stock", "penggabungan saham", "reverse split"],
    "DIVIDEN": ["dividen", "dividend", "pembagian dividen", "dividen tunai", "dividen saham", "bagi dividen", "bagikan dividen"],
    "TENDER OFFER": ["tender offer", "penawaran tender", "tender voluntary", "mandatory tender"],
    "MERGER": ["merger", "penggabungan", "akuisisi", "caplok"],
    "BUYBACK": ["buyback", "pembelian kembali", "buy back"],
    "IPO": ["initial public offering", "penawaran umum perdana", "pencatatan perdana", "melantai di bursa", "ipo"],
    "BONUS": ["saham bonus", "bonus share"],
    "WARAN": ["pelaksanaan waran", "waran seri"],
    "RUPS": ["rups", "rapat umum pemegang saham", "rupslb", "rupst"],
}

CORP_RSS_FEEDS = [
    {"source": "CNBC Aksi Korporasi", "url": "https://www.cnbcindonesia.com/market/rss"},
    {"source": "Kontan Korporasi", "url": "https://www.kontan.co.id/rss/saham"},
    {"source": "Bisnis Market", "url": "https://www.bisnis.com/rss/market"},
]


def fetch_corp_news(config: dict, limit: int = 30) -> list[dict]:
    import feedparser
    articles = []
    for feed_info in CORP_RSS_FEEDS:
        try:
            feed = feedparser.parse(feed_info["url"])
            for entry in feed.entries:
                title = entry.get("title", "").strip()
                url = entry.get("link", "").strip()
                if not title or not url:
                    continue
                summary = entry.get("summary", entry.get("description", ""))
                if summary:
                    summary = re.sub(r"<[^>]+>", "", summary)[:500].strip()
                articles.append({
                    "source": feed_info["source"],
                    "title": title,
                    "url": url,
                    "summary": summary,
                })
                if len(articles) >= limit:
                    break
        except Exception as e:
            logger.error("Gagal parse feed %s: %s", feed_info["url"], e)
    return articles


def classify_corp_action(title: str, summary: str = "") -> Optional[str]:
    text = (title + " " + summary).lower()
    for cat, keywords in CORP_ACTION_KEYWORDS.items():
        for kw in keywords:
            if kw in text:
                return cat
    return None


def filter_corp_actions(articles: list[dict]) -> list[dict]:
    result = []
    for art in articles:
        cat = classify_corp_action(art["title"], art.get("summary", ""))
        if cat:
            tickers = TICKER_RE.findall(art["title"] + " " + art.get("summary", ""))
            ticker = tickers[0] if tickers else None
            art["category"] = cat
            art["ticker"] = ticker
            result.append(art)
    return result


def extract_key_info(title: str, summary: str, category: str) -> str:
    text = title + " " + summary
    patterns = {
        "RIGHT ISSUE": [r"rasio\s*[:=]?\s*(\d+\s*[:]\s*\d+)", r"harga\s*(?:pelaksanaan|tebus|exercise)?\s*(?:Rp\.?\s*)?([\d,.]+)"],
        "STOCK SPLIT": [r"rasio\s*[:=]?\s*(\d+\s*[:]\s*\d+)"],
        "DIVIDEN": [r"(?:Rp\.?\s*)?([\d,.]+)\s*(?:per|/)\s*(?:saham|lembar)", r"dividen\s*(?:Rp\.?\s*)?([\d,.]+)"],
        "TENDER OFFER": [r"harga\s*(?:Rp\.?\s*)?([\d,.]+)", r"(\d+[\d,.]*)\s*(?:persen|%)"],
        "BUYBACK": [r"(?:Rp\.?\s*)?([\d,.]+)\s*(?:miliar|M|triliun|T|juta|Jt)"],
        "IPO": [r"harga\s*(?:IPO|penawaran)?\s*(?:Rp\.?\s*)?([\d,.]+)", r"(\d+[\d,.]*)\s*(?:miliar|M|triliun|T)"],
        "WARAN": [r"harga\s*(?:pelaksanaan|exercise)?\s*(?:Rp\.?\s*)?([\d,.]+)"],
    }
    info = []
    for pat in patterns.get(category, []):
        matches = re.findall(pat, text, re.IGNORECASE)
        for m in matches[:2]:
            if m and m not in info:
                info.append(str(m).strip())
    return ", ".join(info[:2]) if info else "-"


CORP_ACT_PROMPT = """Anda adalah analis corporate action saham Indonesia.

## Corporate Action:
- Emiten: {ticker}
- Kategori: {category}
- Judul: {title}
- Info Tambahan: {key_info}

## Tugas:
Analisis singkat dalam Bahasa Indonesia (maks 5 baris):
1. Jelaskan corporate action ini (1 kalimat)
2. Dampak ke harga: BULLISH / BEARISH / NETRAL + alasan
3. Saran: EXERCISE / JUAL / TAHAN / HINDARI

JANGAN gunakan tools."""
