import os
import sys
from dotenv import load_dotenv
import psycopg2
from psycopg2 import errors
from psycopg2.extras import RealDictCursor
from contextlib import contextmanager
from decimal import Decimal
from io import BytesIO
from typing import Annotated
from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from openpyxl import Workbook
load_dotenv()

app = FastAPI()

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    sys.exit(
        "ERROR: DATABASE_URL is not set.\n"
        "Locally: create a .env file with DATABASE_URL=postgresql://...\n"
        "In production: set it in your Render dashboard."
    )

SHOP_NAME = "ALVA'S Hardware"
SHOP_ADDRESS = "123 Main Road, Bengaluru, KA"
SHOP_PHONE = "+91 9876543210"
SHOP_GSTIN = "29ABCDE1234F1Z5"
SHOP_TZ = "Asia/Kolkata"  # months and receipt dates follow the shop's clock, not UTC

# One row per sale with the amount paid so far. Payments are summed per sale
# BEFORE anything else is joined or summed: joining raw payments repeats the
# sale's total once per payment, which is how the balances used to go wrong.
SALE_BALANCES = """
    SELECT s.id, s.customer_id, s.item, s.total, s.created_at,
           COALESCE(SUM(p.amount), 0) AS paid
    FROM sales s
    LEFT JOIN payments p ON p.sale_id = s.id
    GROUP BY s.id
"""

# Half-open range [start of month, start of next month) in the shop's timezone.
# Used with the parameters from month_params().
IN_MONTH = """
    created_at >= %(start)s::timestamp AT TIME ZONE %(tz)s
    AND created_at < (%(start)s::timestamp + INTERVAL '1 month') AT TIME ZONE %(tz)s
"""


def month_params(month: str) -> dict:
    return {"start": f"{month}-01", "tz": SHOP_TZ}


@contextmanager
def get_conn():
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
    try:
        yield conn
    finally:
        conn.close()


# Decimal, not float: rupees and paise must add up exactly.
Money = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]
RowId = Annotated[int, Field(gt=0, le=2_147_483_647)]  # Postgres INTEGER range
Month = Annotated[str, Query(pattern=r"^20\d{2}-(0[1-9]|1[0-2])$")]


class SaleCreate(BaseModel):
    item: str = Field(min_length=1, max_length=100)
    quantity: int = Field(gt=0, le=100_000)
    price: Money
    customer_id: RowId | None = None  # None = cash sale, set = udhaar


class ExpenseCreate(BaseModel):
    category: str = Field(min_length=1, max_length=100)
    amount: Money
    supplier: str | None = None


class CustomerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    phone: str | None = None


class PaymentCreate(BaseModel):
    sale_id: RowId
    amount: Money


@app.get("/sales")
def get_sales():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM sales")
            sales = cur.fetchall()
    return {"sales": [dict(s) for s in sales]}


@app.post("/sales", status_code=201)
def create_sale(sale: SaleCreate):
    total = sale.quantity * sale.price
    with get_conn() as conn:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    """
                    INSERT INTO sales (item, quantity, price, total, customer_id)
                    VALUES (%s, %s, %s, %s, %s) RETURNING *
                    """,
                    (sale.item, sale.quantity, sale.price, total, sale.customer_id)
                )
            except errors.ForeignKeyViolation:
                raise HTTPException(status_code=404, detail="Customer not found")
            created = cur.fetchone()
        conn.commit()
    return dict(created)


@app.get("/expenses")
def get_expenses():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM expenses")
            expenses = cur.fetchall()
    return {"expenses": [dict(e) for e in expenses]}


@app.post("/expenses", status_code=201)
def create_expense(expense: ExpenseCreate):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO expenses (category, amount, supplier) VALUES (%s, %s, %s) RETURNING *",
                (expense.category, expense.amount, expense.supplier)
            )
            created = cur.fetchone()
        conn.commit()
    return dict(created)


@app.get("/summary")
def get_summary(month: Month):
    params = month_params(month)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COALESCE(SUM(total), 0) AS total FROM sales WHERE {IN_MONTH}", params)
            total_sales = cur.fetchone()["total"]
            cur.execute(f"SELECT COALESCE(SUM(amount), 0) AS total FROM expenses WHERE {IN_MONTH}", params)
            total_expenses = cur.fetchone()["total"]
    return {
        "month": month, "total_sales": total_sales,
        "total_expenses": total_expenses, "profit": total_sales - total_expenses,
    }


def lock_sale(cur, sale_id: int) -> dict:
    """Lock one sale until the transaction ends and return it with its paid amount.

    Every write that depends on "how much is paid" goes through here, so two
    requests for the same sale run one after the other instead of both reading
    the old balance.
    """
    cur.execute("SELECT * FROM sales WHERE id = %s FOR UPDATE", (sale_id,))
    sale = cur.fetchone()
    if sale is None:
        raise HTTPException(status_code=404, detail="Sale not found")
    # Separate statement on purpose: it must run after the lock is held,
    # otherwise it could miss a payment committed while we were waiting.
    cur.execute("SELECT COALESCE(SUM(amount), 0) AS paid FROM payments WHERE sale_id = %s", (sale_id,))
    return {**sale, "paid": cur.fetchone()["paid"]}


@app.delete("/sales/{sale_id}", status_code=204)
def delete_sale(sale_id: int):
    with get_conn() as conn:
        with conn.cursor() as cur:
            if lock_sale(cur, sale_id)["paid"] > 0:
                raise HTTPException(status_code=409, detail="Sale has payments recorded and cannot be deleted")
            cur.execute("DELETE FROM sales WHERE id = %s", (sale_id,))
        conn.commit()


@app.delete("/expenses/{expense_id}", status_code=204)
def delete_expense(expense_id: int):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM expenses WHERE id = %s", (expense_id,))
            rowcount = cur.rowcount
        conn.commit()
    if rowcount == 0:
        raise HTTPException(status_code=404, detail="Expense not found")


@app.put("/sales/{sale_id}")
def update_sale(sale_id: int, sale: SaleCreate):
    total = sale.quantity * sale.price
    with get_conn() as conn:
        with conn.cursor() as cur:
            current = lock_sale(cur, sale_id)
            if total < current["paid"]:
                raise HTTPException(status_code=409, detail=f"Total cannot be less than the {current['paid']} already paid")
            if current["paid"] > 0 and sale.customer_id != current["customer_id"]:
                raise HTTPException(status_code=409, detail="Customer cannot be changed after a payment is recorded")
            try:
                cur.execute(
                    """
                    UPDATE sales SET item = %s, quantity = %s, price = %s, total = %s, customer_id = %s
                    WHERE id = %s RETURNING *
                    """,
                    (sale.item, sale.quantity, sale.price, total, sale.customer_id, sale_id)
                )
            except errors.ForeignKeyViolation:
                raise HTTPException(status_code=404, detail="Customer not found")
            updated = cur.fetchone()
        conn.commit()
    return dict(updated)


@app.put("/expenses/{expense_id}")
def update_expense(expense_id: int, expense: ExpenseCreate):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE expenses SET category = %s, amount = %s, supplier = %s WHERE id = %s",
                (expense.category, expense.amount, expense.supplier, expense_id)
            )
            rowcount = cur.rowcount
        conn.commit()
    if rowcount == 0:
        raise HTTPException(status_code=404, detail="Expense not found")
    return {
        "id": expense_id, "category": expense.category,
        "amount": expense.amount, "supplier": expense.supplier,
    }


@app.post("/customers", status_code=201)
def create_customer(customer: CustomerCreate):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO customers (name, phone) VALUES (%s, %s) RETURNING *",
                (customer.name, customer.phone)
            )
            created = cur.fetchone()
        conn.commit()
    return dict(created)


@app.get("/customers")
def get_customers():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT c.id, c.name, c.phone,
                       COALESCE(SUM(b.total - b.paid), 0) AS outstanding_balance
                FROM customers c
                LEFT JOIN ({SALE_BALANCES}) b ON b.customer_id = c.id
                GROUP BY c.id
                ORDER BY c.name, c.id
            """)
            customers = cur.fetchall()
    return {"customers": [dict(c) for c in customers]}


@app.post("/payments", status_code=201)
def create_payment(payment: PaymentCreate):
    with get_conn() as conn:
        with conn.cursor() as cur:
            sale = lock_sale(cur, payment.sale_id)
            if sale["customer_id"] is None:
                raise HTTPException(status_code=400, detail="Cash sales are already paid")
            remaining = sale["total"] - sale["paid"]
            if payment.amount > remaining:
                raise HTTPException(
                    status_code=400,
                    detail=f"Payment exceeds remaining debt. Remaining: {remaining}"
                )

            cur.execute(
                "INSERT INTO payments (sale_id, amount) VALUES (%s, %s) RETURNING *",
                (payment.sale_id, payment.amount)
            )
            created = cur.fetchone()
        conn.commit()
    return dict(created)


@app.get("/udhaar/total")
def get_total_udhaar():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT COALESCE(SUM(total - paid), 0) AS total_udhaar
                FROM ({SALE_BALANCES}) b
                WHERE customer_id IS NOT NULL
            """)
            result = cur.fetchone()
    return {"total_udhaar": result["total_udhaar"]}


@app.get("/customers/{customer_id}/balance")
def get_customer_balance(customer_id: int):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, name, phone FROM customers WHERE id = %s", (customer_id,))
            customer = cur.fetchone()
            if customer is None:
                raise HTTPException(status_code=404, detail="Customer not found")

            cur.execute(
                f"SELECT * FROM ({SALE_BALANCES}) b WHERE customer_id = %s ORDER BY created_at, id",
                (customer_id,)
            )
            sales_rows = cur.fetchall()

    sales = []
    outstanding_balance = 0
    for row in sales_rows:
        pending = row["total"] - row["paid"]
        outstanding_balance += pending
        sales.append({
            "sale_id": row["id"], "item": row["item"], "total": row["total"],
            "amount_paid": row["paid"], "amount_pending": pending,
            "created_at": row["created_at"],
        })

    return {
        "customer": {"id": customer["id"], "name": customer["name"], "phone": customer["phone"]},
        "outstanding_balance": outstanding_balance,
        "sales": sales,
    }


@app.get("/sales/{sale_id}/receipt")
def get_sale_receipt(sale_id: int):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT *, to_char(created_at AT TIME ZONE %s, 'YYYY-MM-DD') AS sale_date FROM sales WHERE id = %s",
                (SHOP_TZ, sale_id)
            )
            sale = cur.fetchone()
            if sale is None:
                raise HTTPException(status_code=404, detail="Sale not found")

            customer = None
            if sale["customer_id"] is not None:
                cur.execute("SELECT name, phone FROM customers WHERE id = %s", (sale["customer_id"],))
                customer = cur.fetchone()

            cur.execute("SELECT COALESCE(SUM(amount), 0) AS total FROM payments WHERE sale_id = %s", (sale_id,))
            amount_paid = cur.fetchone()["total"]

    amount_pending = sale["total"] - amount_paid
    if sale["customer_id"] is None or amount_pending == 0:  # no customer = cash sale
        status = "PAID"
    elif amount_paid == 0:
        status = "UNPAID (UDHAAR)"
    else:
        status = f"PARTIAL ({amount_paid}/{sale['total']})"

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    y = height - 50
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(50, y, SHOP_NAME)
    pdf.setFont("Helvetica", 10)
    y -= 20; pdf.drawString(50, y, SHOP_ADDRESS)
    y -= 15; pdf.drawString(50, y, f"Phone: {SHOP_PHONE}")
    y -= 15; pdf.drawString(50, y, f"GSTIN: {SHOP_GSTIN}")
    y -= 30; pdf.line(50, y, width - 50, y)
    y -= 25
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(50, y, f"Receipt #{sale['id']}")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(width - 200, y, f"Date: {sale['sale_date']}")

    if customer is not None:
        y -= 25
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(50, y, "Customer:")
        pdf.setFont("Helvetica", 10)
        y -= 15; pdf.drawString(50, y, f"Name: {customer['name']}")
        if customer["phone"]:
            y -= 15; pdf.drawString(50, y, f"Phone: {customer['phone']}")

    y -= 30; pdf.line(50, y, width - 50, y)
    y -= 25
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(50, y, "Item"); pdf.drawString(280, y, "Qty")
    pdf.drawString(360, y, "Price"); pdf.drawString(460, y, "Total")
    y -= 20
    pdf.setFont("Helvetica", 10)
    pdf.drawString(50, y, sale["item"])
    pdf.drawString(280, y, str(sale["quantity"]))
    pdf.drawString(360, y, f"INR {sale['price']:.2f}")
    pdf.drawString(460, y, f"INR {sale['total']:.2f}")
    y -= 30; pdf.line(50, y, width - 50, y)
    y -= 25
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(360, y, "TOTAL:")
    pdf.drawString(460, y, f"INR {sale['total']:.2f}")
    y -= 25
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(50, y, f"Status: {status}")
    y -= 60
    pdf.setFont("Helvetica-Oblique", 9)
    pdf.drawString(50, y, "Thank you for your business")

    pdf.showPage()
    pdf.save()
    pdf_bytes = buffer.getvalue()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="receipt-{sale_id}.pdf"'}
    )


@app.get("/export/ledger")
def export_ledger(month: Month):
    params = month_params(month)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT to_char(created_at AT TIME ZONE %(tz)s, 'YYYY-MM-DD') AS date, type, description, amount_in, amount_out
                FROM (
                    SELECT created_at, 'Sale' AS type, item AS description, total AS amount_in, 0 AS amount_out
                    FROM sales WHERE {IN_MONTH}
                    UNION ALL
                    SELECT created_at, 'Expense', COALESCE(supplier, category), 0, amount
                    FROM expenses WHERE {IN_MONTH}
                ) entries
                ORDER BY created_at
                """,
                params
            )
            rows = cur.fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = f"Ledger {month}"
    headers = ["Date", "Type", "Description", "Amount In (INR)", "Amount Out (INR)"]
    ws.append(headers)
    total_in = 0
    total_out = 0
    for row in rows:
        ws.append([row["date"], row["type"], row["description"], row["amount_in"], row["amount_out"]])
        total_in += row["amount_in"]
        total_out += row["amount_out"]
    ws.append([])
    ws.append(["", "", "TOTALS", total_in, total_out])
    ws.append(["", "", "NET", total_in - total_out, ""])

    buffer = BytesIO()
    wb.save(buffer)
    excel_bytes = buffer.getvalue()

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="ledger-{month}.xlsx"'}
    )


app.mount("/", StaticFiles(directory="static", html=True), name="static")