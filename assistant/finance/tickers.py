"""Registry emiten IDX: seed default ke SQLite + tambah/hapus/list emiten."""

import re

from assistant import db

TICKER_RE = re.compile(r"^[A-Z]{4}$")

SEED_IDX_TICKERS = [
    "BBCA", "BBRI", "BMRI", "BBNI", "TLKM", "ASII", "UNVR", "ICBP",
    "INDF", "HMSP", "GGRM", "KLBF", "UNTR", "ADRO", "PTBA", "ITMG",
    "ANTM", "INCO", "TINS", "MDKA", "EXCL", "ISAT", "TOWR", "TBIG",
    "MTEL", "PGAS", "JSMR", "WIKA", "ADHI", "PTPP", "SMGR", "INTP",
    "CTRA", "BSDE", "LPKR", "PWON", "ACES", "MAPI", "ERAA", "MNCN",
    "SCMA", "CPIN", "JPFA", "MAIN", "WEGE", "BRPT", "TPIA", "AKRA",
    "MEDC", "ELSA", "RAJA", "HRUM", "MYOR", "ULTJ", "AMRT", "SIDO",
    "MIKA", "HEAL", "SILO", "BRIS", "ARTO", "BBTN", "BJTM", "BJBR",
    "BNGA", "BNLI", "MEGA", "AALI", "LSIP", "SIMP", "DNET", "BUKA",
    "GOTO", "EMTK", "BELI", "BLUE", "PANI", "NICE", "ARNA", "TOTO",
    "MARK", "SMSM", "WOOD", "KAEF", "PYFA", "DVLA", "SOHO", "PEHA",
    "MTDL", "LPPF", "RALS", "MAPH", "TSPC", "INKP", "TKIM", "SRTG",
    "ALDO", "IMPC", "WTON", "WSKT", "PPRO", "SMRA", "DMAS", "MTLA",
    "DUTI", "GPRA", "JRPT", "BIRD", "ASSY", "SDMU", "CARS", "TAXI",
    "TAMU", "PZZA", "FAST", "CLEO", "STTP", "SKBM", "ROTI", "ADES",
    "KEJU", "CAMP", "DLTA", "MLBI", "BATA", "BIMA", "KBLV", "SMEV",
    "MPOW", "IBST", "PSAB", "JAWA", "EPMT", "NATO", "JARR", "FAPA",
    "SATO", "VICI", "PSSI", "PANR", "ISAP", "EDGE", "ARCI", "TRON",
    "NPGF", "TEBE", "BESS", "BULL", "FORU", "CBUT", "AGAR", "GRPM",
    "MANG", "SOLA", "AHAP", "VRNA", "RIGS", "KOTA", "LUCK", "BIPI",
    "JMAS", "OMRE", "VISI", "BINO", "LAND", "KJEN", "ZYRX", "CUAN",
    "DCII", "DADA", "NETV", "UVCR", "RELF", "HOPE", "CANI", "FWCT",
    "DEWI", "CARE", "OILS", "FOLK", "KAYU", "POLY", "LMAS", "ASLI",
    "RISJ", "TRUS", "WIFI", "TFAS", "SHIP", "PORT", "HILL", "NSSS",
    "MCOL", "HOMI", "LIFE", "TRUE", "INET", "ZONE", "TECH", "DATA",
    "PMMP", "SFAN", "VOKS", "KBLI", "IKAN", "JAST", "SOSS", "META",
    "AEGS", "OBMD", "KDTM", "LMSH", "BLES", "SINR", "ESTA", "BAPI",
]

def _normalize(ticker: str) -> str:
    raw = (ticker or "").strip().upper()
    if raw.endswith(".JK"):
        raw = raw[:-3]
    if not TICKER_RE.match(raw):
        raise ValueError(f"Kode emiten tidak valid: {ticker!r} (format 4 huruf, contoh BBCA)")
    return raw


def seed_default_tickers(config: dict) -> int:
    """Seed daftar emiten awal ke DB (insert ignore, tidak menimpa data manual)."""
    db.init_db(config)
    with db.session(config) as conn:
        return db.seed_tickers(conn, SEED_IDX_TICKERS, source="seed")


def ensure_seeded(config: dict) -> None:
    db.init_db(config)
    with db.session(config) as conn:
        if db.count_tickers(conn) == 0:
            db.seed_tickers(conn, SEED_IDX_TICKERS, source="seed")


def add_ticker(config: dict, ticker: str, name: str | None = None,
               source: str = "manual") -> dict:
    """Tambahkan emiten IDX baru ke registry DB."""
    code = _normalize(ticker)
    db.init_db(config)
    with db.session(config) as conn:
        db.upsert_ticker(conn, code, name=name, source=source, active=True)
        row = conn.execute("SELECT * FROM tickers WHERE ticker = ?", (code,)).fetchone()
    return dict(row)


def remove_ticker(config: dict, ticker: str) -> bool:
    code = _normalize(ticker)
    db.init_db(config)
    with db.session(config) as conn:
        return db.delete_ticker(conn, code)


def list_tickers(config: dict, active_only: bool = True) -> list[str]:
    ensure_seeded(config)
    with db.session(config) as conn:
        return [r["ticker"] for r in db.get_tickers(conn, active_only=active_only)]


def list_ticker_details(config: dict, active_only: bool = True) -> list[dict]:
    ensure_seeded(config)
    with db.session(config) as conn:
        return db.get_tickers(conn, active_only=active_only)
