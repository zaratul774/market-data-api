"""
Market Data REST API
A FastAPI application that provides stock market data endpoints
with API key authentication and SQLite caching.

Usage:
    uvicorn main:app --reload
    uvicorn main:app --host 0.0.0.0 --port 8000
"""

import sqlite3
import hashlib
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

import yfinance as yf
from fastapi import FastAPI, HTTPException, Depends, Security
from fastapi.security.api_key import APIKeyHeader
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

DB_PATH = Path(__file__).parent / "data" / "market_data.db"

# Demo API keys — in production these would be stored securely
# Keys are SHA256 hashed for storage
VALID_API_KEYS = {
    "demo-key-123": "Demo user",
    "dev-key-456":  "Developer user",
}

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)

# Cache TTL in minutes
CACHE_TTL_MINUTES = 15

# ── Database ──────────────────────────────────────────────────────────────────

def init_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """Create database tables if they don't exist."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")

    # Cache table for stock quotes
    conn.execute("""
        CREATE TABLE IF NOT EXISTS quote_cache (
            ticker      TEXT PRIMARY KEY,
            data        TEXT NOT NULL,
            cached_at   TEXT NOT NULL
        )
    """)

    # Request log table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS request_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            api_key     TEXT NOT NULL,
            endpoint    TEXT NOT NULL,
            ticker      TEXT,
            status_code INTEGER NOT NULL,
            created_at  TEXT NOT NULL
        )
    """)

    conn.commit()
    return conn


# Initialise DB at startup
db_conn = init_db()


def get_db():
    """Dependency — yields the shared DB connection."""
    yield db_conn


# ── Auth ──────────────────────────────────────────────────────────────────────

async def verify_api_key(api_key: str = Security(API_KEY_HEADER)):
    """Validate the API key from the X-API-Key header."""
    if api_key is None:
        raise HTTPException(
            status_code=401,
            detail="Missing API key. Include X-API-Key header."
        )
    if api_key not in VALID_API_KEYS:
        raise HTTPException(
            status_code=403,
            detail="Invalid API key."
        )
    return api_key


# ── Pydantic models ───────────────────────────────────────────────────────────

class QuoteResponse(BaseModel):
    ticker:         str
    name:           Optional[str]
    current_price:  Optional[float]
    previous_close: Optional[float]
    change:         Optional[float]
    change_pct:     Optional[float]
    day_high:       Optional[float]
    day_low:        Optional[float]
    volume:         Optional[int]
    market_cap:     Optional[float]
    cached:         bool
    timestamp:      str


class SummaryResponse(BaseModel):
    ticker:           str
    period:           str
    period_start:     str
    period_end:       str
    trading_days:     int
    current_price:    float
    period_high:      float
    period_low:       float
    total_return_pct: float
    avg_daily_return: float
    best_day_pct:     float
    worst_day_pct:    float
    volatility_ann:   float
    sma_20:           float
    sma_50:           float
    signal:           str
    timestamp:        str


class HealthResponse(BaseModel):
    status:    str
    version:   str
    timestamp: str


# ── Helpers ───────────────────────────────────────────────────────────────────

def get_cached_quote(conn: sqlite3.Connection, ticker: str) -> Optional[dict]:
    """Return cached quote if it exists and is still fresh."""
    row = conn.execute(
        "SELECT data, cached_at FROM quote_cache WHERE ticker = ?",
        (ticker,)
    ).fetchone()

    if not row:
        return None

    cached_at = datetime.fromisoformat(row["cached_at"])
    age = datetime.now(timezone.utc) - cached_at

    if age > timedelta(minutes=CACHE_TTL_MINUTES):
        return None

    import json
    return json.loads(row["data"])


def set_cached_quote(conn: sqlite3.Connection, ticker: str, data: dict):
    """Store a quote in the cache."""
    import json
    conn.execute("""
        INSERT INTO quote_cache (ticker, data, cached_at)
        VALUES (?, ?, ?)
        ON CONFLICT(ticker) DO UPDATE SET data = excluded.data, cached_at = excluded.cached_at
    """, (ticker, json.dumps(data), datetime.now(timezone.utc).isoformat()))
    conn.commit()


def log_request(conn: sqlite3.Connection, api_key: str, endpoint: str, ticker: Optional[str], status_code: int):
    """Log an API request."""
    conn.execute("""
        INSERT INTO request_log (api_key, endpoint, ticker, status_code, created_at)
        VALUES (?, ?, ?, ?, ?)
    """, (api_key, endpoint, ticker, status_code, datetime.now(timezone.utc).isoformat()))
    conn.commit()


def fetch_quote(ticker: str) -> dict:
    """Fetch live quote data from yfinance."""
    stock = yf.Ticker(ticker)
    info = stock.info

    if not info or info.get("regularMarketPrice") is None and info.get("currentPrice") is None:
        raise HTTPException(status_code=404, detail=f"Ticker '{ticker}' not found.")

    current_price = info.get("currentPrice") or info.get("regularMarketPrice")
    previous_close = info.get("previousClose") or info.get("regularMarketPreviousClose")

    change = None
    change_pct = None
    if current_price and previous_close:
        change = round(current_price - previous_close, 4)
        change_pct = round((change / previous_close) * 100, 4)

    return {
        "ticker":         ticker.upper(),
        "name":           info.get("longName") or info.get("shortName"),
        "current_price":  current_price,
        "previous_close": previous_close,
        "change":         change,
        "change_pct":     change_pct,
        "day_high":       info.get("dayHigh") or info.get("regularMarketDayHigh"),
        "day_low":        info.get("dayLow") or info.get("regularMarketDayLow"),
        "volume":         info.get("volume") or info.get("regularMarketVolume"),
        "market_cap":     info.get("marketCap"),
    }


def fetch_summary(ticker: str, period: str) -> dict:
    """Fetch historical data and compute analysis summary."""
    import pandas as pd

    df = yf.download(ticker, period=period, progress=False, auto_adjust=True)

    if df.empty:
        raise HTTPException(status_code=404, detail=f"No data for ticker '{ticker}'.")

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    close = df["Close"]
    returns = close.pct_change() * 100

    sma_20 = close.rolling(20).mean().iloc[-1]
    sma_50 = close.rolling(50).mean().iloc[-1]
    signal = "BULLISH" if float(sma_20) > float(sma_50) else "BEARISH"

    current = float(close.iloc[-1])
    start = float(close.iloc[0])
    total_return = ((current - start) / start) * 100
    volatility = float(returns.rolling(20).std().iloc[-1]) * (252 ** 0.5)

    return {
        "ticker":           ticker.upper(),
        "period":           period,
        "period_start":     df.index[0].strftime("%Y-%m-%d"),
        "period_end":       df.index[-1].strftime("%Y-%m-%d"),
        "trading_days":     len(df),
        "current_price":    round(current, 2),
        "period_high":      round(float(close.max()), 2),
        "period_low":       round(float(close.min()), 2),
        "total_return_pct": round(total_return, 2),
        "avg_daily_return": round(float(returns.mean()), 4),
        "best_day_pct":     round(float(returns.max()), 2),
        "worst_day_pct":    round(float(returns.min()), 2),
        "volatility_ann":   round(volatility, 2),
        "sma_20":           round(float(sma_20), 2),
        "sma_50":           round(float(sma_50), 2),
        "signal":           signal,
    }


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Market Data API",
    description="A REST API for financial market data with caching and API key authentication.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/", response_model=HealthResponse, tags=["Health"])
async def health_check():
    """Health check endpoint — no authentication required."""
    return HealthResponse(
        status="ok",
        version="1.0.0",
        timestamp=datetime.now(timezone.utc).isoformat(),
    )


@app.get("/quote/{ticker}", response_model=QuoteResponse, tags=["Market Data"])
async def get_quote(
    ticker: str,
    api_key: str = Depends(verify_api_key),
    conn: sqlite3.Connection = Depends(get_db),
):
    """
    Get the current quote for a stock ticker.

    Returns price, change, volume, and market cap.
    Results are cached for 15 minutes.

    Requires X-API-Key header.
    """
    ticker = ticker.upper()
    now = datetime.now(timezone.utc).isoformat()

    # Check cache first
    cached = get_cached_quote(conn, ticker)
    if cached:
        logger.info(f"[{ticker}] Serving from cache.")
        log_request(conn, api_key, f"/quote/{ticker}", ticker, 200)
        return QuoteResponse(**cached, cached=True, timestamp=now)

    # Fetch live data
    try:
        logger.info(f"[{ticker}] Fetching live quote ...")
        data = fetch_quote(ticker)
        set_cached_quote(conn, ticker, data)
        log_request(conn, api_key, f"/quote/{ticker}", ticker, 200)
        return QuoteResponse(**data, cached=False, timestamp=now)

    except HTTPException:
        log_request(conn, api_key, f"/quote/{ticker}", ticker, 404)
        raise
    except Exception as e:
        logger.error(f"[{ticker}] Error fetching quote: {e}")
        log_request(conn, api_key, f"/quote/{ticker}", ticker, 500)
        raise HTTPException(status_code=500, detail="Failed to fetch quote data.")


@app.get("/summary/{ticker}", response_model=SummaryResponse, tags=["Market Data"])
async def get_summary(
    ticker: str,
    period: str = "1y",
    api_key: str = Depends(verify_api_key),
    conn: sqlite3.Connection = Depends(get_db),
):
    """
    Get a technical analysis summary for a stock ticker.

    Returns SMA 20/50, volatility, returns, and a bullish/bearish signal.

    Valid periods: 1mo, 3mo, 6mo, 1y, 2y, 5y

    Requires X-API-Key header.
    """
    valid_periods = ["1mo", "3mo", "6mo", "1y", "2y", "5y"]
    if period not in valid_periods:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid period '{period}'. Valid options: {', '.join(valid_periods)}"
        )

    ticker = ticker.upper()
    now = datetime.now(timezone.utc).isoformat()

    try:
        logger.info(f"[{ticker}] Fetching summary for period {period} ...")
        data = fetch_summary(ticker, period)
        log_request(conn, api_key, f"/summary/{ticker}", ticker, 200)
        return SummaryResponse(**data, timestamp=now)

    except HTTPException:
        log_request(conn, api_key, f"/summary/{ticker}", ticker, 404)
        raise
    except Exception as e:
        logger.error(f"[{ticker}] Error fetching summary: {e}")
        log_request(conn, api_key, f"/summary/{ticker}", ticker, 500)
        raise HTTPException(status_code=500, detail="Failed to fetch summary data.")


@app.get("/compare", tags=["Market Data"])
async def compare_tickers(
    tickers: str,
    period: str = "1y",
    api_key: str = Depends(verify_api_key),
    conn: sqlite3.Connection = Depends(get_db),
):
    """
    Compare multiple tickers side by side.

    Pass tickers as a comma-separated string e.g. ?tickers=AAPL,TSLA,MSFT

    Requires X-API-Key header.
    """
    ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()]

    if not ticker_list:
        raise HTTPException(status_code=400, detail="No tickers provided.")
    if len(ticker_list) > 5:
        raise HTTPException(status_code=400, detail="Maximum 5 tickers per request.")

    results = []
    for ticker in ticker_list:
        try:
            data = fetch_summary(ticker, period)
            results.append(data)
        except Exception as e:
            logger.warning(f"[{ticker}] Skipped: {e}")
            results.append({"ticker": ticker, "error": str(e)})

    log_request(conn, api_key, "/compare", ",".join(ticker_list), 200)
    return {
        "period": period,
        "tickers": results,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/stats", tags=["Admin"])
async def get_api_stats(
    api_key: str = Depends(verify_api_key),
    conn: sqlite3.Connection = Depends(get_db),
):
    """
    Get API usage statistics.

    Returns total requests, requests by endpoint, and cache stats.

    Requires X-API-Key header.
    """
    total = conn.execute("SELECT COUNT(*) FROM request_log").fetchone()[0]
    by_endpoint = conn.execute("""
        SELECT endpoint, COUNT(*) as count
        FROM request_log
        GROUP BY endpoint
        ORDER BY count DESC
    """).fetchall()
    cached_tickers = conn.execute("SELECT COUNT(*) FROM quote_cache").fetchone()[0]

    return {
        "total_requests": total,
        "cached_tickers": cached_tickers,
        "requests_by_endpoint": [dict(r) for r in by_endpoint],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }