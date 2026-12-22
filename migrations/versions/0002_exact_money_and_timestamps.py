"""Exact money, real timestamps, and payments that survive a sale delete."""
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    # REAL -> NUMERIC goes through text: a direct cast keeps only 6 significant
    # digits, so 12345.67 would become 12345.7.
    op.execute("""
        ALTER TABLE sales
            ALTER COLUMN price TYPE NUMERIC(10, 2) USING price::text::numeric,
            ALTER COLUMN total TYPE NUMERIC(15, 2) USING total::text::numeric,
            ALTER COLUMN created_at TYPE TIMESTAMPTZ USING created_at::timestamp AT TIME ZONE 'UTC',
            ALTER COLUMN created_at SET DEFAULT NOW()
    """)
    # Rebuild totals from quantity and price, which lost less precision.
    op.execute("UPDATE sales SET total = quantity * price")
    op.execute("""
        ALTER TABLE sales
            ADD CONSTRAINT sales_positive CHECK (quantity > 0 AND price > 0),
            ADD CONSTRAINT sales_total_matches CHECK (total = quantity * price)
    """)
    op.execute("""
        ALTER TABLE expenses
            ALTER COLUMN amount TYPE NUMERIC(10, 2) USING amount::text::numeric,
            ALTER COLUMN created_at TYPE TIMESTAMPTZ USING created_at::timestamp AT TIME ZONE 'UTC',
            ALTER COLUMN created_at SET DEFAULT NOW(),
            ADD CONSTRAINT expenses_positive CHECK (amount > 0)
    """)
    op.execute("""
        ALTER TABLE customers
            ALTER COLUMN created_at TYPE TIMESTAMPTZ USING created_at::timestamp AT TIME ZONE 'UTC',
            ALTER COLUMN created_at SET DEFAULT NOW()
    """)
    op.execute("""
        ALTER TABLE payments
            ALTER COLUMN amount TYPE NUMERIC(10, 2) USING amount::text::numeric,
            ALTER COLUMN paid_at TYPE TIMESTAMPTZ USING paid_at::timestamp AT TIME ZONE 'UTC',
            ALTER COLUMN paid_at SET DEFAULT NOW(),
            ADD CONSTRAINT payments_positive CHECK (amount > 0),
            DROP CONSTRAINT payments_sale_id_fkey,
            ADD CONSTRAINT payments_sale_id_fkey
                FOREIGN KEY (sale_id) REFERENCES sales(id) ON DELETE RESTRICT
    """)


def downgrade():
    raise NotImplementedError("Going back to REAL would lose money precision; restore a backup")
