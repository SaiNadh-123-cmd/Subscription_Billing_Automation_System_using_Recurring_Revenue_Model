"""
Payment Webhook Processor.
Handles incoming asynchronous payment gateway notifications (payment_success, payment_failed, payment_refunded),
updates invoice and subscription lifecycle states via finite state machine, and records audit logs.
"""

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Customer,
    Invoice,
    InvoiceStatus,
    Payment,
    PaymentStatus,
    Subscription,
    SubscriptionStatus,
    utc_now,
)
from app.schemas import PaymentWebhookRequest, PaymentWebhookResponse
from app.services.audit import log_system_event
from app.services.state_machine import transition_subscription, can_transition

router = APIRouter(tags=["Webhooks"])


def process_webhook_event(
    db: Session,
    event: str,
    transaction_id: str,
    invoice_id: int,
    amount: Optional[float] = None,
    performer: str = "payment_gateway",
) -> PaymentWebhookResponse:
    """
    Core business logic processing payment gateway webhook events:
    - 'payment_success': invoice status -> 'paid'; if subscription is 'past_due', transitions to 'active'.
    - 'payment_failed': invoice status -> 'failed'; if subscription is 'active', transitions to 'past_due'.
    - 'payment_refunded': invoice status -> 'refunded', payment status -> 'refunded'; transitions subscription to 'cancelled'.
    """
    invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Invoice with ID {invoice_id} not found.",
        )

    # Find associated payment by transaction_id or invoice_id
    payment = (
        db.query(Payment)
        .filter(Payment.transaction_id == transaction_id)
        .first()
    )
    if not payment:
        payment = (
            db.query(Payment)
            .filter(Payment.invoice_id == invoice.id)
            .order_by(Payment.id.desc())
            .first()
        )

    sub: Optional[Subscription] = invoice.subscription
    now = utc_now()
    normalized_event = event.strip().lower()

    if normalized_event == "payment_success":
        old_status = invoice.status
        invoice.status = InvoiceStatus.PAID.value
        invoice.updated_at = now

        if payment:
            payment.status = PaymentStatus.SUCCESS.value
            payment.payment_date = payment.payment_date or now
            payment.updated_at = now

        # Subscription recovery: If past_due, transition back to active
        if sub and sub.status == SubscriptionStatus.PAST_DUE.value:
            transition_subscription(
                db=db,
                subscription_id=sub.id,
                new_status=SubscriptionStatus.ACTIVE.value,
                action="PAYMENT_RECEIVED",
                performed_by=performer,
            )

        log_system_event(
            db=db,
            entity_type="invoice",
            entity_id=invoice.id,
            action="PAYMENT_SUCCESS",
            old_value={"status": old_status},
            new_value={
                "status": invoice.status,
                "transaction_id": transaction_id,
                "amount": amount or float(invoice.total_amount),
            },
            performed_by=performer,
        )

        message = f"Payment succeeded for Invoice #{invoice.invoice_number}."

    elif normalized_event == "payment_failed":
        old_status = invoice.status
        invoice.status = InvoiceStatus.FAILED.value
        invoice.updated_at = now

        if payment:
            payment.status = PaymentStatus.FAILED.value
            payment.updated_at = now

        # Subscription delinquency: If active, transition to past_due
        if sub and sub.status == SubscriptionStatus.ACTIVE.value:
            transition_subscription(
                db=db,
                subscription_id=sub.id,
                new_status=SubscriptionStatus.PAST_DUE.value,
                action="PAYMENT_FAILED",
                performed_by=performer,
            )

        log_system_event(
            db=db,
            entity_type="invoice",
            entity_id=invoice.id,
            action="PAYMENT_FAILED",
            old_value={"status": old_status},
            new_value={
                "status": invoice.status,
                "transaction_id": transaction_id,
                "amount": amount or float(invoice.total_amount),
            },
            performed_by=performer,
        )

        message = f"Payment failed for Invoice #{invoice.invoice_number}."

    elif normalized_event == "payment_refunded":
        old_status = invoice.status
        invoice.status = InvoiceStatus.REFUNDED.value
        invoice.updated_at = now

        if payment:
            payment.status = PaymentStatus.REFUNDED.value
            payment.updated_at = now

        # Subscription cancellation upon refund if not already cancelled
        if sub and sub.status != SubscriptionStatus.CANCELLED.value:
            if can_transition(sub.status, SubscriptionStatus.CANCELLED.value):
                transition_subscription(
                    db=db,
                    subscription_id=sub.id,
                    new_status=SubscriptionStatus.CANCELLED.value,
                    action="PAYMENT_REFUNDED",
                    performed_by=performer,
                )

        log_system_event(
            db=db,
            entity_type="invoice",
            entity_id=invoice.id,
            action="PAYMENT_REFUNDED",
            old_value={"status": old_status},
            new_value={
                "status": invoice.status,
                "transaction_id": transaction_id,
                "amount": amount or float(invoice.total_amount),
            },
            performed_by=performer,
        )

        message = f"Invoice #{invoice.invoice_number} payment refunded."

    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported webhook event '{event}'. Allowed: 'payment_success', 'payment_failed', 'payment_refunded'.",
        )

    db.commit()
    db.refresh(invoice)
    if sub:
        db.refresh(sub)

    return PaymentWebhookResponse(
        status="processed",
        event=normalized_event,
        invoice_id=invoice.id,
        invoice_status=invoice.status,
        subscription_status=sub.status if sub else None,
        message=message,
    )


@router.post(
    "/payment",
    response_model=PaymentWebhookResponse,
    summary="Process incoming payment gateway webhook events",
)
def handle_payment_webhook(
    payload: PaymentWebhookRequest,
    db: Session = Depends(get_db),
):
    """
    Receives and processes payment gateway notifications:
    - 'payment_success': marks invoice paid and recovers past_due subscriptions.
    - 'payment_failed': marks invoice failed and flags active subscriptions past_due.
    - 'payment_refunded': marks invoice refunded and terminates subscription.
    """
    return process_webhook_event(
        db=db,
        event=payload.event,
        transaction_id=payload.transaction_id,
        invoice_id=payload.invoice_id,
        amount=payload.amount,
        performer="payment_webhook",
    )
