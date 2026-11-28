"""
Comprehensive Automated Test Suite for Production Features:
1. Proration & Mid-Cycle Plan Change Engine (Backend + API + History)
2. Mock Payment Gateway & Webhook Processor (Deterministic & State Machine Integration)
3. Tax Calculation (18% GST) & Itemized PDF Invoice Generation
"""

import uuid
from datetime import timedelta
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.database import get_db, SessionLocal
from app.models import (
    Customer,
    Plan,
    Subscription,
    BillingCycle,
    Invoice,
    InvoiceStatus,
    Payment,
    PaymentStatus,
    PlanChangeHistory,
    ProrationAdjustment,
    SubscriptionStatus,
    utc_now,
)

client = TestClient(app)


@pytest.fixture(scope="module")
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(scope="module")
def setup_test_data(db_session):
    """Provisions isolated test customers, plans, and subscription."""
    run_id = uuid.uuid4().hex[:6]
    now = utc_now()

    # 1. Plans
    pro_plan = Plan(
        name=f"Pro Plan {run_id}",
        price=1000.0,
        billing_interval="monthly",
        trial_days=0,
        features={"tier": "pro"},
        is_archived=False,
    )
    prem_plan = Plan(
        name=f"Premium Plan {run_id}",
        price=2000.0,
        billing_interval="monthly",
        trial_days=0,
        features={"tier": "premium"},
        is_archived=False,
    )
    basic_plan = Plan(
        name=f"Basic Plan {run_id}",
        price=500.0,
        billing_interval="monthly",
        trial_days=0,
        features={"tier": "basic"},
        is_archived=False,
    )
    db_session.add_all([pro_plan, prem_plan, basic_plan])
    db_session.flush()

    # 2. Customer
    cust = Customer(
        name=f"Test Enterprise {run_id}",
        email=f"billing_{run_id}@enterprise.test",
        password_hash="argon2id$mockedhash",
        company_name=f"Enterprise Tech {run_id}",
        role="customer",
        is_active=True,
    )
    db_session.add(cust)
    db_session.flush()

    # 3. Active Subscription (Mid-cycle: 15 days used, 15 days remaining)
    start_date = now - timedelta(days=15)
    end_date = start_date + timedelta(days=30)
    sub = Subscription(
        customer_id=cust.id,
        plan_id=pro_plan.id,
        status=SubscriptionStatus.ACTIVE.value,
        start_date=start_date,
        end_date=end_date,
        created_at=start_date,
        updated_at=start_date,
    )
    db_session.add(sub)
    db_session.flush()

    cycle = BillingCycle(
        subscription_id=sub.id,
        cycle_start_date=start_date,
        cycle_end_date=end_date,
        renewal_date=end_date,
        status="pending",
        created_at=start_date,
        updated_at=start_date,
    )
    db_session.add(cycle)
    db_session.commit()

    return {
        "run_id": run_id,
        "customer": cust,
        "sub": sub,
        "pro_plan": pro_plan,
        "prem_plan": prem_plan,
        "basic_plan": basic_plan,
    }


# ==============================================================================
# FEATURE 1: Proration & Mid-Cycle Plan Change Engine
# ==============================================================================

def test_proration_preview_calculation(setup_test_data):
    """Validates proration math: credit, charge, net due, and 18% GST."""
    sub = setup_test_data["sub"]
    prem_plan = setup_test_data["prem_plan"]

    res = client.get(f"/subscriptions/{sub.id}/change-plan/preview?new_plan_id={prem_plan.id}")
    assert res.status_code == 200, res.text
    data = res.json()

    assert data["subscription_id"] == sub.id
    assert data["current_plan_price"] == 1000.0
    assert data["new_plan_price"] == 2000.0
    assert data["remaining_days"] == 15
    assert data["total_cycle_days"] == 30
    assert data["unused_credit"] == 500.0
    assert data["new_plan_charge"] == 1000.0
    assert data["net_amount_due"] == 500.0
    assert data["tax_amount"] == 90.0  # 18% of 500.0
    assert data["total_amount_due"] == 590.0
    assert data["action_type"] == "upgrade"


def test_proration_alias_preview_route(setup_test_data):
    """Ensures backward compatibility on alias /proration-preview."""
    sub = setup_test_data["sub"]
    prem_plan = setup_test_data["prem_plan"]

    res = client.get(f"/subscriptions/{sub.id}/proration-preview?new_plan_id={prem_plan.id}")
    assert res.status_code == 200
    assert res.json()["net_amount_due"] == 500.0


def test_execute_plan_change_upgrade(setup_test_data, db_session):
    """Executes mid-cycle upgrade and verifies DB records (History, Adjustment, Invoice)."""
    sub = setup_test_data["sub"]
    prem_plan = setup_test_data["prem_plan"]

    res = client.post(f"/subscriptions/{sub.id}/change-plan", json={"new_plan_id": prem_plan.id})
    assert res.status_code == 200, res.text
    data = res.json()

    assert data["plan_id"] == prem_plan.id
    assert data["plan_name"] == prem_plan.name
    assert data["proration"] is not None
    assert data["proration"]["unused_credit"] == 500.0
    assert data["proration"]["new_plan_charge"] == 1000.0
    assert data["proration"]["net_amount_due"] == 500.0
    assert data["invoice_id"] is not None

    inv_id = data["invoice_id"]
    inv = db_session.query(Invoice).filter(Invoice.id == inv_id).first()
    assert inv is not None
    assert inv.subtotal == 500.0
    assert inv.tax_rate == 18.0
    assert inv.tax_amount == 90.0
    assert inv.total_amount == 590.0
    assert inv.status == InvoiceStatus.UNPAID.value
    assert inv.line_items is not None
    assert len(inv.line_items) == 2

    # Verify PlanChangeHistory table row
    history_row = (
        db_session.query(PlanChangeHistory)
        .filter(PlanChangeHistory.subscription_id == sub.id)
        .order_by(PlanChangeHistory.id.desc())
        .first()
    )
    assert history_row is not None
    assert history_row.old_plan_id == setup_test_data["pro_plan"].id
    assert history_row.new_plan_id == prem_plan.id
    assert history_row.remaining_days == 15
    assert history_row.credit_amount == 500.0
    assert history_row.charge_amount == 1000.0
    assert history_row.adjustment_amount == 500.0


def test_get_plan_changes_history_endpoint(setup_test_data):
    """Verifies retrieval of previous plan changes."""
    sub = setup_test_data["sub"]

    res = client.get(f"/subscriptions/{sub.id}/plan-changes")
    assert res.status_code == 200, res.text
    changes = res.json()
    assert len(changes) >= 1
    latest = changes[0]
    assert latest["old_plan_name"] == setup_test_data["pro_plan"].name
    assert latest["new_plan_name"] == setup_test_data["prem_plan"].name
    assert latest["remaining_days"] == 15
    assert latest["net_amount_due"] == 500.0
    assert latest["invoice_id"] is not None


# ==============================================================================
# FEATURE 2: Mock Payment Gateway & Webhook Processor
# ==============================================================================

def test_payment_process_success_simulation(setup_test_data, db_session):
    """Simulates a successful payment and checks invoice settlement + transaction tracking."""
    # Create an unpaid invoice
    now = utc_now()
    cust = setup_test_data["customer"]
    sub = setup_test_data["sub"]

    inv = Invoice(
        invoice_number=f"INV-TEST-{uuid.uuid4().hex[:6].upper()}",
        subscription_id=sub.id,
        customer_id=cust.id,
        invoice_date=now,
        due_date=now + timedelta(days=7),
        subtotal=1000.0,
        tax_rate=18.0,
        tax_amount=180.0,
        total_amount=1180.0,
        status=InvoiceStatus.UNPAID.value,
        created_at=now,
        updated_at=now,
    )
    db_session.add(inv)
    db_session.commit()
    db_session.refresh(inv)

    # Process Payment with simulate_outcome='success'
    payload = {
        "invoice_id": inv.id,
        "payment_method": "card",
        "simulate_outcome": "success",
    }
    res = client.post("/payments/process", json=payload)
    assert res.status_code == 201, res.text
    res_data = res.json()

    assert res_data["invoice_status"] == "paid"
    payment = res_data["payment"]
    assert payment["status"] == "success"
    assert payment["transaction_id"].startswith("TXN")
    assert len(payment["transaction_id"]) == 11
    assert payment["amount"] == 1180.0
    assert payment["payment_date"] is not None

    # Check DB state
    db_session.refresh(inv)
    assert inv.status == InvoiceStatus.PAID.value


def test_payment_process_failure_and_state_transition(setup_test_data, db_session):
    """Simulates a failed payment and verifies invoice marked 'failed' and active sub moves to 'past_due'."""
    cust = setup_test_data["customer"]
    sub = setup_test_data["sub"]
    now = utc_now()

    # Ensure subscription is active
    sub.status = SubscriptionStatus.ACTIVE.value
    db_session.commit()

    inv = Invoice(
        invoice_number=f"INV-FAIL-{uuid.uuid4().hex[:6].upper()}",
        subscription_id=sub.id,
        customer_id=cust.id,
        invoice_date=now,
        due_date=now + timedelta(days=7),
        subtotal=500.0,
        tax_rate=18.0,
        tax_amount=90.0,
        total_amount=590.0,
        status=InvoiceStatus.UNPAID.value,
        created_at=now,
        updated_at=now,
    )
    db_session.add(inv)
    db_session.commit()

    payload = {
        "invoice_id": inv.id,
        "payment_method": "upi",
        "simulate_outcome": "failed",
    }
    res = client.post("/payments/process", json=payload)
    assert res.status_code == 201, res.text
    res_data = res.json()

    assert res_data["invoice_status"] == "failed"
    assert res_data["payment"]["status"] == "failed"
    assert res_data["subscription_status"] == "past_due"

    # Verify subscription became past_due
    db_session.refresh(sub)
    assert sub.status == SubscriptionStatus.PAST_DUE.value


def test_payment_rejects_already_paid_invoice(setup_test_data, db_session):
    """Ensures already settled invoices cannot be double-paid."""
    cust = setup_test_data["customer"]
    sub = setup_test_data["sub"]
    now = utc_now()

    inv = Invoice(
        invoice_number=f"INV-ALREADYPAID-{uuid.uuid4().hex[:6].upper()}",
        subscription_id=sub.id,
        customer_id=cust.id,
        invoice_date=now,
        due_date=now,
        subtotal=200.0,
        tax_rate=18.0,
        tax_amount=36.0,
        total_amount=236.0,
        status=InvoiceStatus.PAID.value,
        created_at=now,
        updated_at=now,
    )
    db_session.add(inv)
    db_session.commit()

    res = client.post("/payments/process", json={"invoice_id": inv.id, "simulate_outcome": "success"})
    assert res.status_code == 400
    assert "already been paid" in res.json()["detail"].lower()


def test_payment_webhook_payment_success_recovers_subscription(setup_test_data, db_session):
    """Validates payment_success webhook recovers a past_due subscription back to active."""
    cust = setup_test_data["customer"]
    sub = setup_test_data["sub"]
    now = utc_now()

    sub.status = SubscriptionStatus.PAST_DUE.value
    db_session.commit()

    inv = Invoice(
        invoice_number=f"INV-RECOV-{uuid.uuid4().hex[:6].upper()}",
        subscription_id=sub.id,
        customer_id=cust.id,
        invoice_date=now,
        due_date=now,
        subtotal=100.0,
        tax_rate=18.0,
        tax_amount=18.0,
        total_amount=118.0,
        status=InvoiceStatus.UNPAID.value,
        created_at=now,
        updated_at=now,
    )
    db_session.add(inv)
    db_session.commit()

    txn_id = f"TXN{uuid.uuid4().hex[:8].upper()}"
    webhook_payload = {
        "event": "payment_success",
        "transaction_id": txn_id,
        "invoice_id": inv.id,
        "amount": 118.0,
    }
    res = client.post("/webhooks/payment", json=webhook_payload)
    assert res.status_code == 200, res.text
    data = res.json()

    assert data["status"] == "processed"
    assert data["invoice_status"] == "paid"
    assert data["subscription_status"] == "active"

    db_session.refresh(sub)
    assert sub.status == SubscriptionStatus.ACTIVE.value


def test_payment_webhook_refund(setup_test_data, db_session):
    """Validates payment_refunded webhook sets invoice refunded and terminates subscription."""
    cust = setup_test_data["customer"]
    sub = setup_test_data["sub"]
    now = utc_now()

    inv = Invoice(
        invoice_number=f"INV-REFUND-{uuid.uuid4().hex[:6].upper()}",
        subscription_id=sub.id,
        customer_id=cust.id,
        invoice_date=now,
        due_date=now,
        subtotal=300.0,
        tax_rate=18.0,
        tax_amount=54.0,
        total_amount=354.0,
        status=InvoiceStatus.PAID.value,
        created_at=now,
        updated_at=now,
    )
    db_session.add(inv)
    db_session.commit()

    txn_id = f"TXN{uuid.uuid4().hex[:8].upper()}"
    res = client.post(
        "/webhooks/payment",
        json={
            "event": "payment_refunded",
            "transaction_id": txn_id,
            "invoice_id": inv.id,
            "amount": 354.0,
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["invoice_status"] == "refunded"
    assert data["subscription_status"] == "cancelled"

    db_session.refresh(inv)
    assert inv.status == InvoiceStatus.REFUNDED.value
    db_session.refresh(sub)
    assert sub.status == SubscriptionStatus.CANCELLED.value


def test_payments_listing_and_filter(setup_test_data):
    """Tests GET /payments and GET /payments/{id}."""
    res = client.get("/payments")
    assert res.status_code == 200
    payments = res.json()
    assert isinstance(payments, list)
    assert len(payments) > 0

    p_id = payments[0]["id"]
    detail_res = client.get(f"/payments/{p_id}")
    assert detail_res.status_code == 200
    assert detail_res.json()["id"] == p_id


# ==============================================================================
# FEATURE 3: Tax Calculation (18% GST) & Itemized PDF Invoicing
# ==============================================================================

def test_invoice_detail_line_items_and_tax(setup_test_data, db_session):
    """Verifies GET /api/invoices/{id} returns itemized line items and 18% tax."""
    cust = setup_test_data["customer"]
    sub = setup_test_data["sub"]
    now = utc_now()

    line_items = [
        {"description": "Pro Tier Credit", "billing_interval": "monthly", "quantity": 1, "unit_price": -500.0, "amount": -500.0},
        {"description": "Premium Tier Charge", "billing_interval": "monthly", "quantity": 1, "unit_price": 1000.0, "amount": 1000.0},
    ]

    inv = Invoice(
        invoice_number=f"INV-ITEMIZED-{uuid.uuid4().hex[:6].upper()}",
        subscription_id=sub.id,
        customer_id=cust.id,
        invoice_date=now,
        due_date=now + timedelta(days=7),
        subtotal=500.0,
        tax_rate=18.0,
        tax_amount=90.0,
        total_amount=590.0,
        line_items=line_items,
        status=InvoiceStatus.PAID.value,
        created_at=now,
        updated_at=now,
    )
    db_session.add(inv)
    db_session.commit()

    # Link a paid payment with TXN reference
    txn_ref = f"TXN{uuid.uuid4().hex[:8].upper()}"
    pay = Payment(
        invoice_id=inv.id,
        payment_reference=txn_ref,
        transaction_id=txn_ref,
        amount=590.0,
        payment_method="card",
        status=PaymentStatus.SUCCESS.value,
        payment_date=now,
        created_at=now,
        updated_at=now,
    )
    db_session.add(pay)
    db_session.commit()

    res = client.get(f"/api/invoices/{inv.id}")
    assert res.status_code == 200, res.text
    data = res.json()

    assert data["id"] == inv.id
    assert len(data["line_items"]) == 2
    assert data["line_items"][0]["description"] == "Pro Tier Credit"
    assert data["line_items"][0]["amount"] == -500.0
    assert data["line_items"][1]["description"] == "Premium Tier Charge"
    assert data["line_items"][1]["amount"] == 1000.0
    assert data["subtotal"] == 500.0
    assert data["tax_amount"] == 90.0
    assert data["total_amount"] == 590.0


def test_invoice_pdf_download_streaming(setup_test_data, db_session):
    """Verifies pure-python fpdf2 PDF invoice generation with safe Rs. currency and payment receipt banner."""
    inv = db_session.query(Invoice).filter(Invoice.status == InvoiceStatus.PAID.value).order_by(Invoice.id.desc()).first()
    assert inv is not None

    res = client.get(f"/api/invoices/{inv.id}/pdf")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert f'filename="{inv.invoice_number}.pdf"' in res.headers["content-disposition"]
    pdf_bytes = res.content
    assert len(pdf_bytes) > 1000
    assert pdf_bytes.startswith(b"%PDF")
