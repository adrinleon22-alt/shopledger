# ShopLedger

**Live demo:** https://shopledger-hx96.onrender.com/

A bookkeeping API for a small hardware shop in India. Built to replace a paper-based ledger with digital sales, expenses, customer credit tracking, and monthly profit calculation.

## Why this exists

My parents run a hardware shop that has tracked everything on paper ever since its initiation.

ShopLedger is a digital bookkeeping system for small hardware shops still operating on paper-based ledgers — a common setup across small retail in India. The goal is to capture sales, expenses, and customer credit (udhaar) in a way that fits existing shop workflows rather than forcing a new one, then surface monthly profit and outstanding-balance reports the owner couldn't easily compute by hand.

## Stack

- **Python 3.14** + **FastAPI** (REST API)
- **PostgreSQL** (persistent storage) with **Alembic** migrations
- **Pydantic** (request validation)
- **ReportLab** (PDF receipt generation)
- **openpyxl** (Excel ledger export)

## Features

- CRUD for sales, expenses, customers, payments
- Exact money: `NUMERIC` in the database, `Decimal` in Python
- Payments protected by foreign keys and row locks, so they can't be lost or double-counted
- Monthly summary endpoint with profit calculation
- Customer balance lookup with `LEFT JOIN` across sales and payments
- Partial payment tracking (udhaar) with business-rule validation
- PDF receipt download per sale
- Excel ledger export per month (`UNION ALL` across sales and expenses)
- Architecture Decision Records in [DECISIONS.md](./DECISIONS.md)
- Roadmap in [IDEAS.md](./IDEAS.md)

## Running locally

Create a `.env` file with `DATABASE_URL=postgresql://...`, then:

```bash
pip install -r requirements.txt
python -m alembic upgrade head
python -m uvicorn main:app --reload
```

Then open `http://127.0.0.1:8000/docs` for interactive API documentation.

## Tests

The tests need their own PostgreSQL database with `test` in its name, because they wipe it.

```bash
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql://user:password@localhost:5432/shopledger_test
python -m pytest
```

## Deploying

Migrations run before the app starts:

```bash
python -m alembic upgrade head && python -m uvicorn main:app --host 0.0.0.0 --port $PORT
```

## Roadmap

Phase 1 (backend) — complete  
Phase 2 — vanilla HTML/CSS/JS frontend  
Phase 3 — deploy to a hosted environment (PostgreSQL migration planned)