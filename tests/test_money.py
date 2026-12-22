from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader


def pay(client, sale_id, amount):
    return client.post("/payments", json={"sale_id": sale_id, "amount": amount})


def balances(client, customer_id):
    """The same debt as reported by the three endpoints that show it."""
    listed = {c["id"]: c["outstanding_balance"] for c in client.get("/customers").json()["customers"]}
    return (
        listed[customer_id],
        client.get(f"/customers/{customer_id}/balance").json()["outstanding_balance"],
        client.get("/udhaar/total").json()["total_udhaar"],
    )


def receipt_text(client, sale_id):
    pdf = client.get(f"/sales/{sale_id}/receipt").content
    return PdfReader(BytesIO(pdf)).pages[0].extract_text()


def test_two_sales_with_the_same_total_both_count(client, customer, add_sale):
    add_sale(500, customer_id=customer)
    add_sale(500, customer_id=customer)
    assert balances(client, customer) == (1000, 1000, 1000)


def test_several_payments_do_not_multiply_the_sale(client, customer, add_sale):
    sale = add_sale(1000, customer_id=customer)
    pay(client, sale, 100)
    pay(client, sale, 100)
    assert balances(client, customer) == (800, 800, 800)


def test_cash_sales_are_not_udhaar(client, customer, add_sale):
    add_sale(300)
    assert balances(client, customer) == (0, 0, 0)


def test_large_amounts_keep_their_paise(client, db, add_sale):
    add_sale(1234567.89)
    assert db("SELECT total FROM sales")[0]["total"] == Decimal("1234567.89")


def test_small_amounts_add_up_exactly(client, customer, add_sale):
    sale = add_sale(0.30, customer_id=customer)
    for _ in range(3):
        assert pay(client, sale, 0.10).status_code == 201
    assert balances(client, customer) == (0, 0, 0)
    assert "Status: PAID" in receipt_text(client, sale)


def test_overpayment_is_rejected(client, customer, add_sale):
    assert pay(client, add_sale(100, customer_id=customer), 100.01).status_code == 400


def test_parallel_payments_cannot_pay_twice(client, customer, add_sale):
    sale = add_sale(100, customer_id=customer)
    with ThreadPoolExecutor(8) as pool:
        codes = sorted(pool.map(lambda _: pay(client, sale, 100).status_code, range(8)))
    assert codes == [201] + [400] * 7


def test_cash_sale_receipt_says_paid_and_takes_no_payment(client, add_sale):
    sale = add_sale(50)
    assert "Status: PAID" in receipt_text(client, sale)
    assert pay(client, sale, 50).status_code == 400


def test_udhaar_receipt_says_unpaid_then_partial(client, customer, add_sale):
    sale = add_sale(50, customer_id=customer)
    assert "UNPAID (UDHAAR)" in receipt_text(client, sale)
    pay(client, sale, 20)
    assert "PARTIAL" in receipt_text(client, sale)


def test_sale_cannot_be_edited_below_what_was_paid(client, customer, add_sale):
    sale = add_sale(1000, customer_id=customer)
    pay(client, sale, 200)
    edit = {"item": "Pipe", "quantity": 1, "price": 50, "customer_id": customer}
    assert client.put(f"/sales/{sale}", json=edit).status_code == 409
    assert client.put(f"/sales/{sale}", json={**edit, "price": 200}).status_code == 200
    assert balances(client, customer) == (0, 0, 0)


def test_customer_is_fixed_once_a_payment_exists(client, customer, add_sale):
    sale = add_sale(1000, customer_id=customer)
    edit = {"item": "Pipe", "quantity": 1, "price": 1000, "customer_id": None}
    pay(client, sale, 200)
    assert client.put(f"/sales/{sale}", json=edit).status_code == 409


def test_deleting_a_sale_never_deletes_payments(client, db, customer, add_sale):
    paid, unpaid = add_sale(100, customer_id=customer), add_sale(100, customer_id=customer)
    pay(client, paid, 40)
    assert client.delete(f"/sales/{paid}").status_code == 409
    assert client.delete(f"/sales/{unpaid}").status_code == 204
    assert db("SELECT COUNT(*) AS n FROM payments")[0]["n"] == 1


@pytest.mark.parametrize("change, status", [
    ({"customer_id": 9999}, 404),
    ({"customer_id": 99999999999}, 422),
    ({"quantity": 99999999999}, 422),
    ({"price": 1.999}, 422),
    ({"price": 0}, 422),
])
def test_bad_sale_input_is_a_clear_error(client, change, status):
    sale = {"item": "Nails", "quantity": 1, "price": 5, **change}
    assert client.post("/sales", json=sale).status_code == status


def test_months_follow_the_shop_clock(client, db, add_sale):
    # 20:00 UTC on 30 November is already 1 December in India.
    add_sale(100)
    db("UPDATE sales SET created_at = '2026-11-30 20:00+00'")
    client.post("/expenses", json={"category": "Rent", "amount": 30})
    db("UPDATE expenses SET created_at = '2026-12-31 18:29+00'")
    assert client.get("/summary?month=2026-11").json()["total_sales"] == 0
    december = client.get("/summary?month=2026-12").json()
    assert (december["total_sales"], december["total_expenses"], december["profit"]) == (100, 30, 70)

    sheet = load_workbook(BytesIO(client.get("/export/ledger?month=2026-12").content)).active
    assert [r[0] for r in sheet.iter_rows(min_row=2, max_row=3, values_only=True)] == ["2026-12-01", "2026-12-31"]


def test_impossible_month_is_rejected(client):
    assert client.get("/summary?month=2026-13").status_code == 422
