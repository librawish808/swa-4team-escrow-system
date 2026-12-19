"""Admin authentication helpers backed by the existing customer_users table."""
from __future__ import annotations

import hmac
import os
import uuid

from .store import CustomerStore, now

ADMIN_EMAIL = "admin@escrow.local"


def admin_username() -> str:
    return os.environ.get("ADMIN_USERNAME", "admin").strip() or "admin"


def admin_password() -> str:
    return os.environ.get("ADMIN_PASSWORD", "admin1234")


def verify_admin_credentials(username: str, password: str) -> bool:
    expected_user = admin_username().encode("utf-8")
    expected_pass = admin_password().encode("utf-8")
    user_ok = hmac.compare_digest(username.encode("utf-8"), expected_user)
    pass_ok = hmac.compare_digest(password.encode("utf-8"), expected_pass)
    return bool(user_ok and pass_ok)


def is_admin_user(user: dict | None) -> bool:
    return user is not None and str(user.get("email", "")).casefold() == ADMIN_EMAIL


def ensure_admin_user(customer: CustomerStore) -> dict:
    """Resolve or provision the reserved internal admin user inside customer.atomic()."""
    row = customer.db.execute(
        "SELECT id FROM customer_users WHERE email=?",
        (ADMIN_EMAIL,),
    ).fetchone()
    if row:
        user_id = row[0]
    else:
        user_id = uuid.uuid4().hex
        customer.db.execute(
            "INSERT INTO customer_users (id, email, name, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, ADMIN_EMAIL, "관리자", "!admin", now()),
        )
    user = customer.user(user_id)
    assert user is not None
    return user
