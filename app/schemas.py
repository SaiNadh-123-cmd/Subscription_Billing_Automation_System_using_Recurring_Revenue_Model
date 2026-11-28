"""
Pydantic Schemas for Request and Response Payloads.
Uses standard Pydantic types without external email-validator dependencies to adhere strictly
to Windows 11 Python 3.14 Application Control constraints.
"""

import re
from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, field_validator

EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")


def validate_email_str(value: str) -> str:
    cleaned = value.strip().lower()
    if not EMAIL_REGEX.match(cleaned):
        raise ValueError("Invalid email format.")
    return cleaned


# ==========================================
# Authentication Schemas
# ==========================================

class SignupRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100, example="Jane Doe")
    email: str = Field(..., min_length=5, max_length=255, example="jane.doe@example.com")
    password: str = Field(..., min_length=6, max_length=100, example="SuperSecret123!")
    company_name: Optional[str] = Field(None, max_length=150, example="Acme Innovations")

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return validate_email_str(v)


class SigninRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255, example="jane.doe@example.com")
    password: str = Field(..., min_length=1, example="SuperSecret123!")

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return validate_email_str(v)


class UserResponse(BaseModel):
    id: int
    name: str
    email: str
    company_name: Optional[str] = None
    role: str
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


# ==========================================
# Plan Management Schemas
# ==========================================

class PlanCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, example="Pro Growth Tier")
    price: float = Field(..., ge=0.0, example=49.99)
    billing_interval: str = Field("monthly", example="monthly")
    trial_days: int = Field(14, ge=0, example=14)
    features: Optional[Dict[str, Any]] = Field(None, example={"seats": 5, "support": "24/7 Priority"})

    @field_validator("billing_interval")
    @classmethod
    def check_interval(cls, v: str) -> str:
        v_clean = v.strip().lower()
        if v_clean not in {"monthly", "yearly"}:
            raise ValueError("billing_interval must be 'monthly' or 'yearly'")
        return v_clean


class PlanUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    price: Optional[float] = Field(None, ge=0.0)
    billing_interval: Optional[str] = None
    trial_days: Optional[int] = Field(None, ge=0)
    features: Optional[Dict[str, Any]] = None

    @field_validator("billing_interval")
    @classmethod
    def check_interval(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            v_clean = v.strip().lower()
            if v_clean not in {"monthly", "yearly"}:
                raise ValueError("billing_interval must be 'monthly' or 'yearly'")
            return v_clean
        return v


class PlanResponse(BaseModel):
    id: int
    name: str
    price: float
    billing_interval: str
    trial_days: int
    features: Optional[Any] = None
    is_archived: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ==========================================
# Customer Management Schemas
# ==========================================

class CustomerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, example="Acme Corp")
    email: str = Field(..., max_length=255, example="billing@acme.com")
    company_name: Optional[str] = Field(None, max_length=150, example="Acme Enterprises LLC")
    password: Optional[str] = Field(None, min_length=6, max_length=100, example="CustomerPass123!")

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        return validate_email_str(v)


class CustomerUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    email: Optional[str] = Field(None, max_length=255)
    company_name: Optional[str] = Field(None, max_length=150)

    @field_validator("email")
    @classmethod
    def check_email(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            return validate_email_str(v)
        return v


class CustomerResponse(BaseModel):
    id: int
    name: str
    email: str
    company_name: Optional[str] = None
    role: str
    is_active: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ==========================================
# Subscription Schemas
# ==========================================

class CreateSubscriptionRequest(BaseModel):
    customer_id: Optional[int] = Field(None, description="Required for direct admin creation, defaults to current_user if omitted", example=1)
    plan_id: int = Field(..., example=1)
    start_immediately_active: bool = Field(False, description="Override trial period and activate immediately", example=False)
    status: Optional[str] = Field(None, example="trial")


class SubscriptionPlanChangeRequest(BaseModel):
    new_plan_id: int = Field(..., example=2)


class ProrationPreviewResponse(BaseModel):
    subscription_id: int
    current_plan_id: int
    current_plan_name: str
    current_plan_price: float
    new_plan_id: int
    new_plan_name: str
    new_plan_price: float
    billing_interval: str
    remaining_days: int
    total_cycle_days: int
    unused_credit: float
    new_plan_charge: float
    net_amount_due: float
    tax_amount: float = 0.0
    total_amount_due: float = 0.0
    credit_amount: Optional[float] = None
    charge_amount: Optional[float] = None
    adjustment_amount: Optional[float] = None
    action_type: str  # "upgrade", "downgrade", "no_change"


class ProrationAdjustmentResponse(BaseModel):
    id: int
    subscription_id: int
    customer_id: int
    old_plan_id: int
    new_plan_id: int
    old_plan_name: str
    new_plan_name: str
    remaining_days: int
    total_days: int
    unused_credit: float
    new_plan_charge: float
    net_amount_due: float
    credit_amount: Optional[float] = None
    charge_amount: Optional[float] = None
    adjustment_amount: Optional[float] = None
    invoice_id: Optional[int] = None
    invoice_number: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class PlanChangeHistoryItem(BaseModel):
    id: int
    subscription_id: Optional[int] = None
    old_plan_id: Optional[int] = None
    new_plan_id: Optional[int] = None
    old_plan_name: str
    new_plan_name: str
    remaining_days: int
    unused_credit: float
    new_plan_charge: float
    net_amount_due: float
    credit_amount: Optional[float] = None
    charge_amount: Optional[float] = None
    adjustment_amount: Optional[float] = None
    invoice_id: Optional[int] = None
    invoice_number: Optional[str] = None
    created_at: datetime
    changed_at: Optional[datetime] = None
    formatted_date: Optional[str] = None

    class Config:
        from_attributes = True


class SubscriptionPlanChangeResponse(BaseModel):
    id: int
    customer_id: int
    plan_id: int
    status: str
    start_date: datetime
    end_date: Optional[datetime] = None
    trial_end_date: Optional[datetime] = None
    paused_at: Optional[datetime] = None
    activated_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    status_changed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    plan_name: Optional[str] = None
    plan_price: Optional[float] = None
    allowed_transitions: Optional[List[str]] = None
    proration: Optional[ProrationAdjustmentResponse] = None
    invoice_id: Optional[int] = None
    invoice_number: Optional[str] = None

    class Config:
        from_attributes = True


class SubscriptionTransitionRequest(BaseModel):
    new_status: str = Field(
        ...,
        description="Target status: 'trial', 'active', 'paused', 'past_due', 'cancelled'",
        example="active",
    )


class SubscriptionResponse(BaseModel):
    id: int
    customer_id: int
    plan_id: int
    status: str
    start_date: datetime
    end_date: Optional[datetime] = None
    trial_end_date: Optional[datetime] = None
    paused_at: Optional[datetime] = None
    activated_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    status_changed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    plan_name: Optional[str] = None
    plan_price: Optional[float] = None
    allowed_transitions: Optional[List[str]] = None

    class Config:
        from_attributes = True


class CustomerDetailResponse(CustomerResponse):
    subscriptions: List[SubscriptionResponse] = []


class SubscriptionTransitionsResponse(BaseModel):
    subscription_id: int
    current_status: str
    allowed_transitions: List[str]
    is_terminal: bool


# ==========================================
# Billing Engine & Invoice Schemas
# ==========================================

class BillingEngineTriggerResponse(BaseModel):
    processed_subscriptions: int
    new_invoices_created: int
    details: Optional[List[Dict[str, Any]]] = None


class InvoiceResponse(BaseModel):
    id: int
    invoice_number: str
    subscription_id: int
    customer_id: int
    billing_cycle_id: Optional[int] = None
    invoice_date: datetime
    due_date: datetime
    subtotal: float
    tax_rate: float = 18.0
    tax_amount: float
    total_amount: float
    line_items: Optional[Any] = None
    status: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class InvoiceListItemResponse(InvoiceResponse):
    customer_name: Optional[str] = None
    customer_email: Optional[str] = None
    customer_company: Optional[str] = None
    plan_name: Optional[str] = None
    billing_interval: Optional[str] = None


class InvoiceLineItem(BaseModel):
    description: str
    plan_name: str
    billing_interval: str
    quantity: int = 1
    unit_price: float
    amount: float


class InvoiceDetailResponse(InvoiceListItemResponse):
    subscription_status: Optional[str] = None
    cycle_start_date: Optional[datetime] = None
    cycle_end_date: Optional[datetime] = None
    tax_rate: float = 0.18
    line_items: List[InvoiceLineItem] = []


class InvoiceGenerationResponse(BaseModel):
    generated_count: int
    skipped_count: int
    invoices: List[InvoiceListItemResponse] = []


class BillingCycleResponse(BaseModel):
    id: int
    subscription_id: int
    cycle_start_date: datetime
    cycle_end_date: datetime
    renewal_date: datetime
    status: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


# ==========================================
# Payment & Webhook Schemas
# ==========================================

class PaymentProcessRequest(BaseModel):
    invoice_id: int = Field(..., example=1)
    amount: Optional[float] = Field(None, ge=0.0, example=590.0)
    payment_method: Optional[str] = Field("card", example="card")  # card, upi, bank_transfer, net_banking
    simulate_outcome: Optional[str] = Field(None, description="'success', 'failed', or null for realistic auto simulation", example="success")


class PaymentResponse(BaseModel):
    id: int
    invoice_id: int
    invoice_number: Optional[str] = None
    customer_id: Optional[int] = None
    customer_name: Optional[str] = None
    customer_email: Optional[str] = None
    subscription_id: Optional[int] = None
    payment_reference: str
    transaction_id: Optional[str] = None
    amount: float
    payment_method: str
    status: str
    payment_date: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class PaymentProcessResponse(BaseModel):
    payment: PaymentResponse
    invoice_status: str
    subscription_status: Optional[str] = None
    message: str


class PaymentWebhookRequest(BaseModel):
    event: str = Field(..., description="'payment_success', 'payment_failed', 'payment_refunded'", example="payment_success")
    transaction_id: str = Field(..., example="TXN8A9B7C1D")
    invoice_id: int = Field(..., example=1)
    amount: Optional[float] = Field(None, example=590.0)
    timestamp: Optional[datetime] = None


class PaymentWebhookResponse(BaseModel):
    status: str
    event: str
    invoice_id: int
    invoice_status: str
    subscription_status: Optional[str] = None
    message: str


# ==========================================
# Audit Logging Schemas
# ==========================================

class AuditLogResponse(BaseModel):
    id: int
    entity_type: str
    entity_id: int
    action: str
    old_value: Optional[Any] = None
    new_value: Optional[Any] = None
    performed_by: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True
