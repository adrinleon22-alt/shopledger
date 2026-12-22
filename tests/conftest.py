import os
from pathlib import Path
from urllib.parse import urlparse

import pytest

# Tests wipe every table, so they only ever run on a database named *test*.
# DATABASE_URL is replaced before main is imported: .env never overrides it.
url = os.environ.get("TEST_DATABASE_URL", "")
if "test" not in urlparse(url).path:
    pytest.exit("Set TEST_DATABASE_URL to a database with 'test' in its name", returncode=1)
os.environ["DATABASE_URL"] = url

ROOT = Path(__file__).parent.parent
os.chdir(ROOT)

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

import main


@pytest.fixture(scope="session", autouse=True)
def schema():
    command.upgrade(Config(ROOT / "alembic.ini"), "head")


@pytest.fixture
def db():
    """Run SQL directly, for setting dates and checking what was stored."""
    def run(sql, params=None):
        with main.get_conn() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else None
            conn.commit()
            return rows
    return run


@pytest.fixture
def client(db):
    db("TRUNCATE payments, sales, expenses, customers, sessions, users RESTART IDENTITY")
    return TestClient(main.app)


@pytest.fixture
def customer(client):
    return client.post("/customers", json={"name": "Ramesh"}).json()["id"]


@pytest.fixture
def add_sale(client):
    def add(price, quantity=1, customer_id=None, item="Paint"):
        r = client.post("/sales", json={
            "item": item, "quantity": quantity, "price": price, "customer_id": customer_id,
        })
        assert r.status_code == 201, r.text
        return r.json()["id"]
    return add
