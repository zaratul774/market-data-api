# Market Data API

A REST API for financial market data built with FastAPI. Provides real-time stock quotes, technical analysis summaries, and multi-ticker comparisons with API key authentication and SQLite caching.

## Features

- **API key authentication** — all data endpoints require an `X-API-Key` header
- **Quote endpoint** — current price, change, volume, and market cap
- **Summary endpoint** — SMA 20/50, EMA, volatility, returns, and bullish/bearish signal
- **Compare endpoint** — side-by-side analysis of up to 5 tickers
- **SQLite caching** — quotes cached for 15 minutes to reduce API calls
- **Request logging** — every API call is logged to the database
- **Auto-generated docs** — Swagger UI available at `/docs`
- **Test suite** — 30+ unit tests with mocked dependencies

## Tech Stack

- **FastAPI** — modern async web framework
- **yfinance** — live market data
- **SQLite** — caching and request logging
- **Pydantic** — request/response validation
- **pytest** — unit tests

## Installation

**1. Clone the repo**
```bash
git clone https://github.com/zaratul774/market-data-api
cd market-data-api
```

**2. Create a virtual environment**
```bash
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
```

**3. Install dependencies**
```bash
pip install -r requirements.txt
```

**4. Run the server**
```bash
uvicorn main:app --reload
```

The API will be available at `http://localhost:8000`

## API Keys

Two demo keys are included for testing:

| Key | User |
|-----|------|
| `demo-key-123` | Demo user |
| `dev-key-456` | Developer user |

Include the key in the `X-API-Key` header with every request.

## Endpoints

### `GET /`
Health check — no authentication required.

### `GET /quote/{ticker}`
Get current quote for a stock ticker.

```bash
curl -H "X-API-Key: demo-key-123" http://localhost:8000/quote/AAPL
```

```json
{
  "ticker": "AAPL",
  "name": "Apple Inc.",
  "current_price": 198.15,
  "previous_close": 195.20,
  "change": 2.95,
  "change_pct": 1.511,
  "day_high": 200.10,
  "day_low": 196.30,
  "volume": 52341200,
  "market_cap": 3050000000000,
  "cached": false,
  "timestamp": "2025-03-14T10:00:00+00:00"
}
```

### `GET /summary/{ticker}?period=1y`
Get technical analysis summary.

Valid periods: `1mo`, `3mo`, `6mo`, `1y`, `2y`, `5y`

```bash
curl -H "X-API-Key: demo-key-123" http://localhost:8000/summary/AAPL?period=6mo
```

### `GET /compare?tickers=AAPL,TSLA,MSFT&period=1y`
Compare up to 5 tickers side by side.

```bash
curl -H "X-API-Key: demo-key-123" "http://localhost:8000/compare?tickers=AAPL,TSLA,MSFT"
```

### `GET /stats`
API usage statistics — total requests, requests by endpoint, cached tickers.

## Interactive Docs

Once the server is running, visit:
- **Swagger UI**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc

## Running Tests

```bash
pytest tests/ -v
```

## Project Structure

```
market-data-api/
├── main.py              # FastAPI app, routes, auth, caching
├── requirements.txt     # Dependencies
├── tests/
│   ├── __init__.py
│   └── test_main.py     # Unit tests with mocked dependencies
├── data/
│   └── market_data.db   # SQLite database (auto-created)
└── README.md
```

## License

MIT