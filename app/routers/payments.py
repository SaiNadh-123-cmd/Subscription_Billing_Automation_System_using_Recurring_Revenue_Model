"""
Payment Gateway Integration & Transaction Processing API Router.
Provides deterministic mock payment simulation, unique transaction tracking (TXNxxxxxxxx),
payment record persistence, and payment history listing.
"""

import random
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.auth import get_optional_user
from app.database import get_db
from app.models import (
    Customer,
    Invoice,
    InvoiceStatus,
    Payment,
    PaymentStatus,
    Subscription,
    utc_now,
)
from app.schemas import (
    PaymentProcessRequest,
    PaymentProcessResponse,
    PaymentResponse,
)
from app.routers.webhooks import process_webhook_event

router = APIRouter(tags=["Payments"])


def _serialize_payment(p: Payment) -> PaymentResponse:
    """Helper to convert Payment ORM model to enriched PaymentResponse schema."""
    inv = p.invoice
    sub = inv.subscription if inv else None
    cust = inv.customer if inv else None

    return PaymentResponse(
        id=p.id,
        invoice_id=p.invoice_id,
        invoice_number=inv.invoice_number if inv else None,
        customer_id=cust.id if cust else None,
        customer_name=cust.name if cust else None,
        customer_email=cust.email if cust else None,
        subscription_id=sub.id if sub else None,
        payment_reference=p.payment_reference,
        transaction_id=p.transaction_id or p.payment_reference,
        amount=float(p.amount),
        payment_method=p.payment_method,
        status=p.status,
        payment_date=p.payment_date,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


@router.post(
    "/process",
    response_model=PaymentProcessResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Process payment for an invoice with realistic or deterministic gateway simulation",
)
def process_payment(
    payload: PaymentProcessRequest,
    current_user: Optional[Customer] = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    """
    Executes mock payment processing against an invoice:
    - Validates invoice existence and un-paid state.
    - Generates a unique 11-character gateway transaction ID (TXN + 8 hex alphanumeric characters).
    - Supports simulated outcome overrides ('success', 'failed') or realistic 85/15 distribution.
    - Dispatches webhook events internally to update invoice/subscription state machines.
    - Returns payment transaction receipt and updated billing state.
    """
    invoice = (
        db.query(Invoice)
        .options(
            joinedload(Invoice.subscription),
            joinedload(Invoice.customer),
        )
        .filter(Invoice.id == payload.invoice_id)
        .first()
    )
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Invoice with ID {payload.invoice_id} not found.",
        )

    # Rejection of already settled or void invoices
    if invoice.status == InvoiceStatus.PAID.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invoice #{invoice.invoice_number} has already been paid.",
        )
    if invoice.status == InvoiceStatus.VOID.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot pay voided invoice #{invoice.invoice_number}.",
        )

    amount = round(float(payload.amount if payload.amount is not None else invoice.total_amount), 2)
    payment_method = (payload.payment_method or "card").strip().lower()

    # Generate unique TXN + 8 uppercase alphanumeric characters
    transaction_id = f"TXN{uuid.uuid4().hex[:8].upper()}"

    # Determine outcome: explicit simulation parameter takes precedence
    if payload.simulate_outcome:
        sim = payload.simulate_outcome.strip().lower()
        if sim == "success":
            payment_status = PaymentStatus.SUCCESS.value
        elif sim == "failed":
            payment_status = PaymentStatus.FAILED.value
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid simulate_outcome. Allowed values: 'success', 'failed'.",
            )
    else:
        # Realistic 85% success / 15% gateway failure distribution
        payment_status = (
            PaymentStatus.SUCCESS.value if random.random() < 0.85 else PaymentStatus.FAILED.value
        )

    now = utc_now()
    new_payment = Payment(
        invoice_id=invoice.id,
        payment_reference=transaction_id,
        transaction_id=transaction_id,
        amount=amount,
        payment_method=payment_method,
        status=payment_status,
        payment_date=now if payment_status == PaymentStatus.SUCCESS.value else None,
        created_at=now,
        updated_at=now,
    )
    db.add(new_payment)
    db.flush()

    # Automatically trigger webhook state-machine lifecycle integration
    webhook_event = (
        "payment_success" if payment_status == PaymentStatus.SUCCESS.value else "payment_failed"
    )
    performer = current_user.email if current_user else "payment_gateway"

    process_webhook_event(
        db=db,
        event=webhook_event,
        transaction_id=transaction_id,
        invoice_id=invoice.id,
        amount=amount,
        performer=performer,
    )

    db.refresh(new_payment)
    db.refresh(invoice)

    msg = (
        f"Payment of Rs. {amount:,.2f} completed successfully (TXN: {transaction_id})."
        if payment_status == PaymentStatus.SUCCESS.value
        else f"Payment processing failed by gateway (TXN: {transaction_id})."
    )

    return PaymentProcessResponse(
        payment=_serialize_payment(new_payment),
        invoice_status=invoice.status,
        subscription_status=invoice.subscription.status if invoice.subscription else None,
        message=msg,
    )


@router.get(
    "",
    response_model=List[PaymentResponse],
    summary="List payments with status and invoice filters",
)
def list_payments(
    status_filter: Optional[str] = Query(None, alias="status", description="Filter by payment status ('success', 'failed', 'refunded', 'pending')"),
    invoice_id: Optional[int] = Query(None, description="Filter by invoice ID"),
    search: Optional[str] = Query(None, description="Search by transaction ID or invoice number"),
    db: Session = Depends(get_db),
):
    """
    Returns payment transaction records joined with invoice and customer context.
    Supports filtering by status, invoice ID, and search terms.
    """
    query = (
        db.query(Payment)
        .options(
            joinedload(Payment.invoice).joinedload(Invoice.subscription),
            joinedload(Payment.invoice).joinedload(Invoice.customer),
        )
    )

    if status_filter and status_filter.strip() and status_filter.strip().lower() != "all":
        query = query.filter(Payment.status == status_filter.strip().lower())

    if invoice_id is not None:
        query = query.filter(Payment.invoice_id == invoice_id)

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.join(Payment.invoice).filter(
            or_(
                Payment.transaction_id.ilike(term),
                Payment.payment_reference.ilike(term),
                Invoice.invoice_number.ilike(term),
            )
        )

    payments = query.order_by(Payment.created_at.desc(), Payment.id.desc()).all()
    return [_serialize_payment(p) for p in payments]


@router.get(
    "/{id}",
    response_model=PaymentResponse,
    summary="Get payment details by ID",
)
def get_payment(
    id: int,
    db: Session = Depends(get_db),
):
    """Retrieves full details for a specific payment transaction."""
    payment = (
        db.query(Payment)
        .options(
            joinedload(Payment.invoice).joinedload(Invoice.subscription),
            joinedload(Payment.invoice).joinedload(Invoice.customer),
        )
        .filter(Payment.id == id)
        .first()
    )
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Payment with ID {id} not found.",
        )
    return _serialize_payment(payment)
