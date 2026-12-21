"""Scraper berita saham Indonesia dari berbagai sumber."""

import logging
import re
import urllib.request
from datetime import datetime, timezone
from typing import Optional
from xml.etree import ElementTree

try:
    import feedparser
except ImportError:
    feedparser = None
from lxml import html

from assistant import db

logger = logging.getLogger(__name__)

RSS_FEEDS = [
    {
        "source": "CNBC Indonesia",
        "url": "https://www.cnbcindonesia.com/market/rss",
        "category": "market",
    },
    {
        "source": "CNBC Indonesia",
        "url": "https://www.cnbcindonesia.com/entrepreneur/rss",
        "category": "business",
    },
    {
        "source": "Kontan",
        "url": "https://www.kontan.co.id/rss/saham",
        "category": "market",
    },
    {
        "source": "Kontan",
        "url": "https://www.kontan.co.id/rss/investasi",
        "category": "market",
    },
    {
        "source": "Bisnis.com",
        "url": "https://www.bisnis.com/rss/market",
        "category": "market",
    },
]

IDX_TICKER_PATTERN = re.compile(r'\b([A-Z]{4})\b')
TICKER_KEYWORDS = {
    "saham", "IHSG", "BEI", "IDX", "bursa", "IPO", "dividen", "laba",
    "rugi", "rekomendasi", "target harga", "rights issue", "stock split",
}

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def fetch_rss(config: dict, limit_per_feed: int = 10):
    if feedparser is None:
        logger.warning("feedparser belum terinstal; RSS dilewati")
        return 0
    total = 0
    with db.session(config) as conn:
        for feed_info in RSS_FEEDS:
            try:
                feed = feedparser.parse(feed_info["url"])
                count = 0
                for entry in feed.entries:
                    if count >= limit_per_feed:
                        break
                    title = entry.get("title", "").strip()
                    url = entry.get("link", "").strip()
                    if not title or not url:
                        continue
                    published = entry.get("published", entry.get("updated", ""))
                    summary = entry.get("summary", entry.get("description", ""))
                    if summary:
                        summary = re.sub(r"<[^>]+>", "", summary)[:500].strip()
                    tickers = IDX_TICKER_PATTERN.findall(title + " " + summary)
                    ticker = tickers[0] if tickers else None
                    db.insert_news(conn, feed_info["source"], ticker, title, url,
                                   published, summary, None)
                    count += 1
                    total += 1
                logger.info("RSS %s: %d artikel", feed_info["source"], count)
            except Exception as e:
                logger.error("Gagal parse RSS %s: %s", feed_info["url"], e)
    return total


def fetch_idx_announcements(config: dict, max_items: int = 20):
    try:
        req = urllib.request.Request(
            "https://www.idx.co.id/primary/ListedCompany/GetAnnouncement",
            data=b"",
            headers={"User-Agent": USER_AGENT, "Referer": "https://www.idx.co.id/"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            content = resp.read().decode("utf-8", errors="ignore")
        count = 0
        tree = html.fromstring(content) if content else None
        with db.session(config) as conn:
            if tree is not None:
                items = tree.xpath("//tr")[:max_items]
                for item in items:
                    cols = item.xpath(".//td")
                    if len(cols) < 3:
                        continue
                    ticker_text = cols[0].text_content().strip() if len(cols) > 0 else ""
                    ticker_match = IDX_TICKER_PATTERN.search(ticker_text)
                    ticker = ticker_match.group(1) if ticker_match else None
                    title = cols[1].text_content().strip() if len(cols) > 1 else ""
                    if not title:
                        continue
                    url = ""
                    links = cols[1].xpath(".//a/@href")
                    if links:
                        url = links[0]
                        if not url.startswith("http"):
                            url = "https://www.idx.co.id" + url
                    db.insert_news(conn, "IDX", ticker, title, url, None, None, None)
                    count += 1
        return count
    except Exception as e:
        logger.error("Gagal fetch IDX announcements: %s", e)
        return 0


def find_ticker_news(config: dict, ticker: str) -> list[dict]:
    with db.session(config) as conn:
        return db.get_recent_news(conn, ticker, limit=10)


def find_market_news(config: dict, limit: int = 15) -> list[dict]:
    with db.session(config) as conn:
        return db.get_recent_news(conn, limit=limit)
