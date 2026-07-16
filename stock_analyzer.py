"""Technical analysis engine: indikator teknikal dan sinyal trading."""

import logging
from typing import Optional

import numpy as np

import stock_db as db

logger = logging.getLogger(__name__)


def _sma(series: np.ndarray, window: int) -> np.ndarray:
    result = np.full_like(series, np.nan, dtype=np.float64)
    if len(series) < window:
        return result
    cumsum = np.cumsum(np.insert(series, 0, 0))
    result[window - 1:] = (cumsum[window:] - cumsum[:-window]) / window
    return result


def _ema(series: np.ndarray, window: int) -> np.ndarray:
    result = np.full_like(series, np.nan, dtype=np.float64)
    if len(series) < window:
        return result
    result[window - 1] = np.mean(series[:window])
    alpha = 2.0 / (window + 1)
    for i in range(window, len(series)):
        result[i] = alpha * series[i] + (1 - alpha) * result[i - 1]
    return result


def _rsi(close: np.ndarray, window: int = 14) -> np.ndarray:
    result = np.full_like(close, np.nan, dtype=np.float64)
    if len(close) < window + 1:
        return result
    delta = np.diff(close)
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_gain = np.full(len(close), np.nan, dtype=np.float64)
    avg_loss = np.full(len(close), np.nan, dtype=np.float64)
    avg_gain[window] = np.mean(gain[:window])
    avg_loss[window] = np.mean(loss[:window])
    for i in range(window, len(close) - 1):
        avg_gain[i + 1] = (avg_gain[i] * (window - 1) + gain[i]) / window
        avg_loss[i + 1] = (avg_loss[i] * (window - 1) + loss[i]) / window
    for i in range(window, len(close)):
        if avg_loss[i] == 0:
            result[i] = 100.0
        else:
            rs = avg_gain[i] / avg_loss[i]
            result[i] = 100.0 - (100.0 / (1.0 + rs))
    return result


def _macd(close: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    ema_fast = _ema(close, fast)
    ema_slow = _ema(close, slow)
    macd_line = ema_fast - ema_slow
    signal_line = _ema(macd_line[slow - 1:], signal)
    signal_full = np.full_like(close, np.nan, dtype=np.float64)
    start = slow - 1 + signal - 1
    if start < len(signal_full):
        signal_full[start:] = signal_line[signal - 1:]
    histogram = macd_line - signal_full
    return macd_line, signal_full, histogram


def _bollinger_bands(close: np.ndarray, window: int = 20, std_dev: float = 2.0) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    middle = _sma(close, window)
    result_upper = np.full_like(close, np.nan, dtype=np.float64)
    result_lower = np.full_like(close, np.nan, dtype=np.float64)
    result_width = np.full_like(close, np.nan, dtype=np.float64)
    for i in range(window - 1, len(close)):
        std = np.std(close[i - window + 1:i + 1])
        result_upper[i] = middle[i] + std_dev * std
        result_lower[i] = middle[i] - std_dev * std
        result_width[i] = (result_upper[i] - result_lower[i]) / middle[i] * 100
    return middle, result_upper, result_lower, result_width


def _volume_sma(volume: np.ndarray, window: int = 20) -> np.ndarray:
    return _sma(volume, window)


def compute_indicators(prices: list[dict]) -> Optional[dict]:
    if not prices or len(prices) < 50:
        return None

    sorted_prices = sorted(prices, key=lambda x: x["trade_date"])
    close = np.array([p["close"] for p in sorted_prices], dtype=np.float64)
    high = np.array([p["high"] for p in sorted_prices], dtype=np.float64)
    low = np.array([p["low"] for p in sorted_prices], dtype=np.float64)
    volume = np.array([p["volume"] for p in sorted_prices], dtype=np.int64)

    n = len(close)
    latest_idx = n - 1

    ma5 = _sma(close, 5)
    ma10 = _sma(close, 10)
    ma20 = _sma(close, 20)
    ma50 = _sma(close, 50)
    ma200 = _sma(close, 200) if n >= 200 else np.full(n, np.nan)

    rsi14 = _rsi(close, 14)
    macd_line, signal_line, histogram = _macd(close)
    bb_middle, bb_upper, bb_lower, bb_width = _bollinger_bands(close)
    vol_sma20 = _volume_sma(volume, 20)

    atr = _compute_atr(high, low, close, 14)
    stoch_k, stoch_d = _stochastic(high, low, close, 14, 3)

    def _last(arr):
        return float(arr[latest_idx]) if not np.isnan(arr[latest_idx]) else None

    latest_vol = int(volume[latest_idx])
    avg_vol_20 = float(np.mean(volume[-20:])) if len(volume) >= 20 else 0
    vol_ratio = latest_vol / avg_vol_20 if avg_vol_20 > 0 else 1.0

    prev_close = float(close[latest_idx - 1]) if n >= 2 else None
    change_pct = ((float(close[latest_idx]) / prev_close) - 1) * 100 if prev_close else None

    macd_change = None
    if (latest_idx >= 1 and latest_idx < len(histogram) and
            not np.isnan(histogram[latest_idx]) and not np.isnan(histogram[latest_idx - 1])):
        macd_change = float(histogram[latest_idx] - histogram[latest_idx - 1])

    return {
        "ticker": sorted_prices[latest_idx]["ticker"],
        "date": sorted_prices[latest_idx]["trade_date"],
        "last_trade_date": sorted_prices[latest_idx]["trade_date"],
        "open": float(close[latest_idx]),
        "high": _last(high) if isinstance(high[latest_idx], (int, float)) else float(high[latest_idx]),
        "low": _last(low) if isinstance(low[latest_idx], (int, float)) else float(low[latest_idx]),
        "close": float(close[latest_idx]),
        "volume": latest_vol,
        "prev_close": prev_close,
        "change_pct": change_pct,
        "volume_ratio": vol_ratio,
        "ma5": _last(ma5),
        "ma10": _last(ma10),
        "ma20": _last(ma20),
        "ma50": _last(ma50),
        "ma200": _last(ma200),
        "rsi": _last(rsi14),
        "macd": _last(macd_line),
        "macd_signal": _last(signal_line),
        "macd_histogram": _last(histogram),
        "macd_change": macd_change,
        "bb_middle": _last(bb_middle),
        "bb_upper": _last(bb_upper),
        "bb_lower": _last(bb_lower),
        "bb_width": _last(bb_width),
        "atr": _last(atr),
        "stoch_k": _last(stoch_k),
        "stoch_d": _last(stoch_d),
        "sma_vol20": float(vol_sma20[latest_idx]) if not np.isnan(vol_sma20[latest_idx]) else None,
    }


def _compute_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, window: int = 14) -> np.ndarray:
    n = len(close)
    tr = np.zeros(n, dtype=np.float64)
    for i in range(1, n):
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
    tr[0] = high[0] - low[0]
    return _sma(tr, window)


def _stochastic(high: np.ndarray, low: np.ndarray, close: np.ndarray,
                k_window: int = 14, d_window: int = 3) -> tuple[np.ndarray, np.ndarray]:
    n = len(close)
    stoch_k = np.full(n, np.nan, dtype=np.float64)
    for i in range(k_window - 1, n):
        highest = np.max(high[i - k_window + 1:i + 1])
        lowest = np.min(low[i - k_window + 1:i + 1])
        if highest - lowest != 0:
            stoch_k[i] = ((close[i] - lowest) / (highest - lowest)) * 100
        else:
            stoch_k[i] = 50.0
    stoch_d = _sma(stoch_k, d_window)
    return stoch_k, stoch_d


def generate_signals(indicators: dict) -> list[dict]:
    if not indicators:
        return []
    signals = []

    rsi = indicators.get("rsi")
    if rsi is not None:
        if rsi < 30:
            signals.append({"type": "RSI_OVERSOLD", "strength": "strong" if rsi < 25 else "moderate",
                            "detail": f"RSI = {rsi:.1f} (oversold)", "direction": "BUY"})
        elif rsi > 70:
            signals.append({"type": "RSI_OVERBOUGHT", "strength": "strong" if rsi > 75 else "moderate",
                            "detail": f"RSI = {rsi:.1f} (overbought)", "direction": "SELL"})

    ma5 = indicators.get("ma5")
    ma20 = indicators.get("ma20")
    if ma5 and ma20:
        if ma5 > ma20:
            signals.append({"type": "MA_CROSSOVER_BULLISH", "strength": "moderate",
                            "detail": f"MA5 ({ma5:.0f}) > MA20 ({ma20:.0f})", "direction": "BUY"})
        else:
            signals.append({"type": "MA_CROSSOVER_BEARISH", "strength": "moderate",
                            "detail": f"MA5 ({ma5:.0f}) < MA20 ({ma20:.0f})", "direction": "SELL"})

    close = indicators.get("close")
    ma50 = indicators.get("ma50")
    ma200 = indicators.get("ma200")
    if close and ma50:
        if close > ma50:
            signals.append({"type": "ABOVE_MA50", "strength": "weak",
                            "detail": f"Harga ({close:.0f}) > MA50 ({ma50:.0f})", "direction": "BUY"})
        else:
            signals.append({"type": "BELOW_MA50", "strength": "weak",
                            "detail": f"Harga ({close:.0f}) < MA50 ({ma50:.0f})", "direction": "SELL"})
    if close and ma200:
        if close > ma200:
            signals.append({"type": "ABOVE_MA200", "strength": "weak",
                            "detail": f"Harga ({close:.0f}) > MA200 ({ma200:.0f})", "direction": "BUY"})
        else:
            signals.append({"type": "BELOW_MA200", "strength": "weak",
                            "detail": f"Harga ({close:.0f}) < MA200 ({ma200:.0f})", "direction": "SELL"})

    macd = indicators.get("macd")
    macd_signal = indicators.get("macd_signal")
    macd_change = indicators.get("macd_change")
    if macd is not None and macd_signal is not None:
        if macd > macd_signal:
            dir_signal = {"type": "MACD_BULLISH", "strength": "strong" if macd > 0 else "moderate",
                          "detail": f"MACD ({macd:.2f}) > Signal ({macd_signal:.2f})", "direction": "BUY"}
        else:
            dir_signal = {"type": "MACD_BEARISH", "strength": "strong" if macd < 0 else "moderate",
                          "detail": f"MACD ({macd:.2f}) < Signal ({macd_signal:.2f})", "direction": "SELL"}
        if macd_change is not None and macd_change > 0:
            dir_signal["strength"] = "stronger" if dir_signal["strength"] == "strong" else "moderate"
        signals.append(dir_signal)

    bb_upper = indicators.get("bb_upper")
    bb_lower = indicators.get("bb_lower")
    if close and bb_upper and bb_lower:
        if close >= bb_upper:
            signals.append({"type": "BB_OVERBOUGHT", "strength": "moderate",
                            "detail": f"Harga ({close:.0f}) >= BB Upper ({bb_upper:.0f})", "direction": "SELL"})
        elif close <= bb_lower:
            signals.append({"type": "BB_OVERSOLD", "strength": "moderate",
                            "detail": f"Harga ({close:.0f}) <= BB Lower ({bb_lower:.0f})", "direction": "BUY"})

    vol_ratio = indicators.get("volume_ratio", 1.0)
    if vol_ratio > 2.0:
        signals.append({"type": "VOLUME_SPIKE", "strength": "moderate",
                        "detail": f"Volume {vol_ratio:.1f}x rata-rata", "direction": "NEUTRAL"})
    elif vol_ratio > 3.0:
        signals.append({"type": "VOLUME_SPIKE_HUGE", "strength": "strong",
                        "detail": f"Volume {vol_ratio:.1f}x rata-rata", "direction": "NEUTRAL"})

    stoch_k = indicators.get("stoch_k")
    stoch_d = indicators.get("stoch_d")
    if stoch_k is not None and stoch_d is not None:
        if stoch_k < 20 and stoch_d < 20:
            signals.append({"type": "STOCH_OVERSOLD", "strength": "moderate",
                            "detail": f"Stoch K={stoch_k:.1f} D={stoch_d:.1f}", "direction": "BUY"})
        elif stoch_k > 80 and stoch_d > 80:
            signals.append({"type": "STOCH_OVERBOUGHT", "strength": "moderate",
                            "detail": f"Stoch K={stoch_k:.1f} D={stoch_d:.1f}", "direction": "SELL"})

    return signals


def compute_score(signals: list[dict]) -> dict:
    buy_count = 0
    sell_count = 0
    buy_strength = 0.0
    sell_strength = 0.0
    weights = {"strong": 3, "stronger": 4, "moderate": 2, "weak": 1}

    for s in signals:
        w = weights.get(s["strength"], 1)
        if s["direction"] == "BUY":
            buy_count += 1
            buy_strength += w
        elif s["direction"] == "SELL":
            sell_count += 1
            sell_strength += w

    total = buy_strength + sell_strength
    buy_pct = (buy_strength / total * 100) if total > 0 else 50.0

    if buy_pct >= 70:
        verdict = "STRONG_BUY"
    elif buy_pct >= 55:
        verdict = "BUY"
    elif buy_pct >= 45:
        verdict = "HOLD"
    elif buy_pct >= 30:
        verdict = "SELL"
    else:
        verdict = "STRONG_SELL"

    return {
        "verdict": verdict,
        "buy_signals": buy_count,
        "sell_signals": sell_count,
        "buy_strength": buy_strength,
        "sell_strength": sell_strength,
        "buy_pct": round(buy_pct, 1),
    }


def analyze_ticker(config: dict, ticker: str) -> Optional[dict]:
    conn = db.get_connection(config)
    try:
        prices = db.get_prices(conn, ticker, days=365)
        if not prices:
            return None
        indicators = compute_indicators(prices)
        if not indicators:
            return None
        signals = generate_signals(indicators)
        score = compute_score(signals)
        return {
            "indicators": indicators,
            "signals": signals,
            "score": score,
        }
    finally:
        conn.close()


def screen_market(config: dict, min_signals: int = 3) -> list[dict]:
    conn = db.get_connection(config)
    try:
        tickers = db.get_all_tickers(conn)
    finally:
        conn.close()

    results = []
    for ticker in tickers:
        analysis = analyze_ticker(config, ticker)
        if not analysis:
            continue
        s = analysis["score"]
        if s["buy_signals"] + s["sell_signals"] < min_signals:
            continue
        results.append({
            "ticker": ticker,
            "close": analysis["indicators"]["close"],
            "change_pct": analysis["indicators"]["change_pct"],
            "verdict": s["verdict"],
            "buy_pct": s["buy_pct"],
            "buy_signals": s["buy_signals"],
            "sell_signals": s["sell_signals"],
            "signals": analysis["signals"],
        })

    results.sort(key=lambda x: x["buy_pct"], reverse=True)
    return results
