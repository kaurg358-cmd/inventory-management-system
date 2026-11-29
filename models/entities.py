"""Domain constants and server-side validation helpers."""

from __future__ import annotations

import re
from typing import Any

VALID_USER_ROLES = ("admin", "manager", "staff")
VALID_SUPPLIER_STATUSES = ("active", "inactive")
VALID_TRANSACTION_TYPES = ("STOCK_IN", "STOCK_OUT", "ADJUSTMENT", "PURCHASE_RECEIPT")
VALID_STOCK_OUT_REASONS = (
    "Sale",
    "Internal Usage",
    "Damage / Spoilage",
    "Customer Order",
    "Return to Supplier",
    "Other",
)
VALID_PO_STATUSES = ("Pending", "Approved", "Partially Received", "Completed", "Cancelled")
OPEN_PO_STATUSES = ("Pending", "Approved", "Partially Received")
VALID_DEMAND_MODES = ("configured", "observed", "blended")

class ValidationError(ValueError):
    """Raised when user input fails domain validation."""

def require_non_empty(value: Any, field_name: str, max_len: int = 255) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValidationError(f"{field_name} is required.")
    if len(text) > max_len:
        raise ValidationError(f"{field_name} must be at most {max_len} characters.")
    return text

def optional_str(value: Any, max_len: int = 1000) -> str:
    text = str(value or "").strip()
    if len(text) > max_len:
        return text[:max_len]
    return text

def parse_non_negative_int(value: Any, field_name: str, default: int | None = None) -> int:
    if (value is None or str(value).strip() == "") and default is not None:
        return default
    try:
        num = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field_name} must be a valid integer.") from exc
    if num < 0:
        raise ValidationError(f"{field_name} cannot be negative.")
    return num

def parse_positive_int(value: Any, field_name: str) -> int:
    num = parse_non_negative_int(value, field_name)
    if num <= 0:
        raise ValidationError(f"{field_name} must be greater than zero.")
    return num

def parse_signed_int(value: Any, field_name: str) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field_name} must be a valid integer.") from exc
    if num == 0:
        raise ValidationError(f"{field_name} cannot be zero.")
    return num

def parse_non_negative_float(value: Any, field_name: str, default: float | None = None) -> float:
    if (value is None or str(value).strip() == "") and default is not None:
        return default
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field_name} must be a valid number.") from exc
    if num < 0:
        raise ValidationError(f"{field_name} cannot be negative.")
    return round(num, 4)

def validate_email(value: Any, required: bool = False) -> str:
    text = str(value or "").strip()
    if not text:
        if required:
            raise ValidationError("Email address is required.")
        return ""
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", text):
        raise ValidationError("Email address format is invalid.")
    return text.lower()
