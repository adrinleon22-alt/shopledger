"""Schema as init_db() created it.

IF NOT EXISTS lets the same migration run on the existing Neon database
(does nothing) and on an empty one (creates everything).
"""
from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS customers (
            id          SERIAL PRIMARY KEY,
            name        TEXT    NOT NULL,
            phone       TEXT,
            created_at  TEXT    NOT NULL
        )
    """)

    op.execute("""
        CREATE TABLE IF NOT EXISTS sales (
            id          SERIAL PRIMARY KEY,
            item        TEXT    NOT NULL,
            quantity    INTEGER NOT NULL,
            price       REAL    NOT NULL,
            total       REAL    NOT NULL,
            customer_id INTEGER REFERENCES customers(id),
            created_at  TEXT    NOT NULL
        )
    """)

    op.execute("""
        CREATE TABLE IF NOT EXISTS expenses (
            id          SERIAL PRIMARY KEY,
            category    TEXT    NOT NULL,
            amount      REAL    NOT NULL,
            supplier    TEXT,
            created_at  TEXT    NOT NULL
        )
    """)

    op.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            id       SERIAL PRIMARY KEY,
            sale_id  INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
            amount   REAL    NOT NULL,
            paid_at  TEXT    NOT NULL
        )
    """)

    op.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id            SERIAL PRIMARY KEY,
            username      TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role          TEXT NOT NULL CHECK (role IN ('owner', 'employee')),
            is_active     BOOLEAN NOT NULL DEFAULT true,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    op.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL
        )
    """)


def downgrade():
    raise NotImplementedError("Restore a backup instead of dropping the ledger")
