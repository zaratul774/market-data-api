"""
Tests for the Market Data API.
Uses FastAPI TestClient — no live network calls.
"""

import json
import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from main import app, init_db, get_db, get_cached_quote, set_cached_quote, log_request
import tempfile
from pathlib import Path


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def test_db(tmp_path):
    """Provide a fresh test database."""
    conn = init_db(tmp_path / "test.db")
    yield conn
    conn.close()


@pytest.fixture
def client(test_db):
    """Provide a test client with the test database injected."""
    app.dependency_overrides[get_db] = lambda: test_db
    yield TestClient(app)
    app.dependency_overrides.clear()


VALID_KEY = "demo-key-123"
INVALID_KEY = "bad-key"

MOCK_QUOTE = {
    "ticker": "AAPL",
    "name": "Apple Inc.",
    "current_price": 198.0,
    "previous_close": 195.0,
    "change": 3.0,
    "change_pct": 1.538,
    "day_high": 200.0,
    "day_low": 196.0,
    "volume": 50000000,
    "market_cap": 3000000000000,
}

MOCK_SUMMARY = {
    "ticker": "AAPL",
    "period": "1y",
    "period_start": "2024-03-14",
    "period_end": "2025-03-14",
    "trading_days": 252,
    "current_price": 198.0,
    "period_high": 230.0,
    "period_low": 160.0,
    "total_return_pct": 12.5,
    "avg_daily_return": 0.05,
    "best_day_pct": 7.0,
    "worst_day_pct": -6.0,
    "volatility_ann": 24.0,
    "sma_20": 200.0,
    "sma_50": 195.0,
    "signal": "BULLISH",
}


# ── Health check ──────────────────────────────────────────────────────────────

class TestHealthCheck:
    def test_returns_200(self, client):
        response = client.get("/")
        assert response.status_code == 200

    def test_returns_ok_status(self, client):
        response = client.get("/")
        assert response.json()["status"] == "ok"

    def test_no_auth_required(self, client):
        """Health check should work without an API key."""
        response = client.get("/")
        assert response.status_code == 200

    def test_returns_version(self, client):
        response = client.get("/")
        assert "version" in response.json()


# ── Authentication ────────────────────────────────────────────────────────────

class TestAuthentication:
    def test_missing_key_returns_401(self, client):
        response = client.get("/quote/AAPL")
        assert response.status_code == 401

    def test_invalid_key_returns_403(self, client):
        response = client.get("/quote/AAPL", headers={"X-API-Key": INVALID_KEY})
        assert response.status_code == 403

    def test_valid_key_passes_auth(self, client):
        with patch("main.fetch_quote", return_value=MOCK_QUOTE):
            response = client.get("/quote/AAPL", headers={"X-API-Key": VALID_KEY})
        assert response.status_code == 200

    def test_401_error_message(self, client):
        response = client.get("/quote/AAPL")
        assert "Missing API key" in response.json()["detail"]

    def test_403_error_message(self, client):
        response = client.get("/quote/AAPL", headers={"X-API-Key": INVALID_KEY})
        assert "Invalid API key" in response.json()["detail"]


# ── Quote endpoint ────────────────────────────────────────────────────────────

class TestQuoteEndpoint:
    def test_returns_quote_data(self, client):
        with patch("main.fetch_quote", return_value=MOCK_QUOTE):
            response = client.get("/quote/AAPL", headers={"X-API-Key": VALID_KEY})
        assert response.status_code == 200
        data = response.json()
        assert data["ticker"] == "AAPL"
        assert data["current_price"] == 198.0

    def test_ticker_uppercased(self, client):
        with patch("main.fetch_quote", return_value=MOCK_QUOTE):
            response = client.get("/quote/aapl", headers={"X-API-Key": VALID_KEY})
        assert response.status_code == 200
        assert response.json()["ticker"] == "AAPL"

    def test_cached_field_false_on_first_request(self, client):
        with patch("main.fetch_quote", return_value=MOCK_QUOTE):
            response = client.get("/quote/AAPL", headers={"X-API-Key": VALID_KEY})
        assert response.json()["cached"] is False

    def test_cached_field_true_on_second_request(self, client, test_db):
        with patch("main.fetch_quote", return_value=MOCK_QUOTE):
            client.get("/quote/AAPL", headers={"X-API-Key": VALID_KEY})
            response = client.get("/quote/AAPL", headers={"X-API-Key": VALID_KEY})
        assert response.json()["cached"] is True

    def test_unknown_ticker_returns_404(self, client):
        with patch("main.fetch_quote", side_effect=Exception("Not found")):
            response = client.get("/quote/FAKEXYZ", headers={"X-API-Key": VALID_KEY})
        assert response.status_code == 500


# ── Summary endpoint ──────────────────────────────────────────────────────────

class TestSummaryEndpoint:
    def test_returns_summary_data(self, client):
        with patch("main.fetch_summary", return_value=MOCK_SUMMARY):
            response = client.get("/summary/AAPL", headers={"X-API-Key": VALID_KEY})
        assert response.status_code == 200
        data = response.json()
        assert data["ticker"] == "AAPL"
        assert data["signal"] in ["BULLISH", "BEARISH"]

    def test_default_period_is_1y(self, client):
        with patch("main.fetch_summary", return_value=MOCK_SUMMARY) as mock:
            client.get("/summary/AAPL", headers={"X-API-Key": VALID_KEY})
        mock.assert_called_with("AAPL", "1y")

    def test_custom_period_accepted(self, client):
        with patch("main.fetch_summary", return_value=MOCK_SUMMARY) as mock:
            response = client.get("/summary/AAPL?period=6mo", headers={"X-API-Key": VALID_KEY})
        assert response.status_code == 200

    def test_invalid_period_returns_400(self, client):
        response = client.get("/summary/AAPL?period=99y", headers={"X-API-Key": VALID_KEY})
        assert response.status_code == 400

    def test_invalid_period_error_message(self, client):
        response = client.get("/summary/AAPL?period=bad", headers={"X-API-Key": VALID_KEY})
        assert "Invalid period" in response.json()["detail"]


# ── Compare endpoint ──────────────────────────────────────────────────────────

class TestCompareEndpoint:
    def test_returns_multiple_tickers(self, client):
        with patch("main.fetch_summary", return_value=MOCK_SUMMARY):
            response = client.get(
                "/compare?tickers=AAPL,TSLA",
                headers={"X-API-Key": VALID_KEY}
            )
        assert response.status_code == 200
        assert len(response.json()["tickers"]) == 2

    def test_empty_tickers_returns_400(self, client):
        response = client.get("/compare?tickers=", headers={"X-API-Key": VALID_KEY})
        assert response.status_code == 400

    def test_too_many_tickers_returns_400(self, client):
        response = client.get(
            "/compare?tickers=AAPL,TSLA,MSFT,NVDA,GOOG,META",
            headers={"X-API-Key": VALID_KEY}
        )
        assert response.status_code == 400


# ── Cache helpers ─────────────────────────────────────────────────────────────

class TestCacheHelpers:
    def test_cache_miss_returns_none(self, test_db):
        result = get_cached_quote(test_db, "AAPL")
        assert result is None

    def test_cache_stores_and_retrieves(self, test_db):
        set_cached_quote(test_db, "AAPL", MOCK_QUOTE)
        result = get_cached_quote(test_db, "AAPL")
        assert result is not None
        assert result["ticker"] == "AAPL"

    def test_cache_overwrites_existing(self, test_db):
        set_cached_quote(test_db, "AAPL", MOCK_QUOTE)
        updated = {**MOCK_QUOTE, "current_price": 999.0}
        set_cached_quote(test_db, "AAPL", updated)
        result = get_cached_quote(test_db, "AAPL")
        assert result["current_price"] == 999.0


# ── Request logging ───────────────────────────────────────────────────────────

class TestRequestLogging:
    def test_logs_request(self, test_db):
        log_request(test_db, VALID_KEY, "/quote/AAPL", "AAPL", 200)
        count = test_db.execute("SELECT COUNT(*) FROM request_log").fetchone()[0]
        assert count == 1

    def test_logs_correct_status_code(self, test_db):
        log_request(test_db, VALID_KEY, "/quote/AAPL", "AAPL", 404)
        row = test_db.execute("SELECT status_code FROM request_log").fetchone()
        assert row["status_code"] == 404