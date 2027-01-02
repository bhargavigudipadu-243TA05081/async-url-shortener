# High-Throughput Async URL Shortener & Telemetry Engine

An asynchronous FastAPI microservice that generates collision-safe Base62 short URLs with custom vanity aliases, TTL expiry, PNG QR code generation, and non-blocking click analytics.

## Tech Stack
- **Python 3.11+**
- **FastAPI** & **Uvicorn**
- **SQLAlchemy Async** + **SQLite (`aiosqlite`)**
- **Pydantic v2**
- **Pytest** + **pytest-asyncio** + **pytest-cov**

## Quick Start

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open Swagger UI at: `http://127.0.0.1:8000/docs`

## Running Tests & Coverage

```bash
pytest --cov=app --cov-report=term-missing
```
