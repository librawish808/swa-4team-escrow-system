"""Authenticated customer API, isolated from the technical QAS demonstrations."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import sqlite3
import time
import uuid
from typing import Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from starlette.datastructures import MutableHeaders

from ..transaction.models import InvalidTransition
from ..transaction.models import TransactionStatus as S
from ..transaction.repository import ConcurrentModificationError
from .admin_auth import (
    ADMIN_EMAIL,
    ensure_admin_user,
    is_admin_user,
    verify_admin_credentials,
)
from .store import (
    SESSION_SECONDS,
    CustomerStore,
    digest,
    now,
    password_hash,
    password_matches,
)
from .supabase_auth import SupabaseAuthError, SupabaseAuthVerifier

COOKIE = "escrow_customer_session"
DEFAULT_ORIGINS = "http://localhost:3000,http://127.0.0.1:3000"


class CustomerRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()
        async def handler(request: Request):
            try:
                return await original(request)
            except RequestValidationError:
                return JSONResponse(status_code=422, content={"detail": "입력 형식을 확인하세요. 필수 항목과 글자 수, 금액을 확인해 주세요."})
            except (ConcurrentModificationError, InvalidTransition, sqlite3.IntegrityError,
                    psycopg.IntegrityError, psycopg.errors.SerializationFailure, psycopg.errors.DeadlockDetected):
                return JSONResponse(status_code=409, content={"detail": "거래가 변경되었습니다. 현재 상태를 확인한 뒤 다시 시도하세요."})
            except sqlite3.OperationalError:
                return JSONResponse(status_code=503, content={"detail": "저장 결과를 확인할 수 없습니다. 잠시 후 거래 상태를 새로고침해 주세요."})
        return handler


router = APIRouter(prefix="/api/customer", route_class=CustomerRoute)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Payload):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=10, max_length=128, strict=True)


class Signup(Credentials):
    name: str = Field(min_length=2, max_length=40, strict=True)

    @field_validator("name")
    @classmethod
    def meaningful_name(cls, value):
        value = value.strip()
        if len(value) < 2:
            raise ValueError("이름은 두 글자 이상 입력하세요")
        return value


class AdminLogin(Payload):
    username: str = Field(min_length=1, max_length=64, strict=True)
    password: str = Field(min_length=1, max_length=128, strict=True)


class TransactionInput(Payload):
    title: str = Field(min_length=2, max_length=100, strict=True)
    description: str = Field(default="", max_length=2000, strict=True)
    amount: int = Field(ge=1000, le=100000000, strict=True)

    @field_validator("title", "description")
    @classmethod
    def trim_text(cls, value, info):
        value = value.strip()
        if info.field_name == "title" and len(value) < 2:
            raise ValueError("상품명을 입력하세요")
        return value


class RecipientInput(Payload):
    recipient_name: str = Field(min_length=2, max_length=40, strict=True)
    recipient_phone: str = Field(pattern=r"^01[016789]-?\d{3,4}-?\d{4}$", strict=True)
    postal_code: str = Field(pattern=r"^\d{5}$", strict=True)
    address: str = Field(min_length=5, max_length=200, strict=True)
    address_detail: str = Field(default="", max_length=200, strict=True)

    @field_validator("recipient_name", "address", "address_detail")
    @classmethod
    def trim_recipient(cls, value, info):
        value = value.strip()
        minimum = {"recipient_name": 2, "address": 5, "address_detail": 0}[info.field_name]
        if len(value) < minimum:
            raise ValueError("배송지 정보를 확인하세요")
        return value


class WaybillInput(Payload):
    carrier: Literal["CJ대한통운", "우체국택배", "한진택배", "롯데택배"]
    waybill_no: str = Field(pattern=r"^\d{8,20}$", strict=True)


def store(request: Request) -> CustomerStore:
    return request.app.state.customer_store


def supabase_auth(request: Request) -> SupabaseAuthVerifier:
    return getattr(request.app.state, "supabase_auth", None) or SupabaseAuthVerifier.from_env()


def _extract_bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization")
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.casefold() != "bearer":
        return None
    return token.strip()


def _with_admin_flag(value: dict) -> dict:
    user = value.get("user")
    if user is None:
        return value
    return {**value, "user": {**user, "is_admin": is_admin_user(user)}}


def _authenticate_bearer(request: Request, token: str, customer: CustomerStore) -> dict:
    verifier = supabase_auth(request)
    if not verifier.enabled:
        raise HTTPException(401, "Supabase 인증이 구성되지 않았습니다.")
    try:
        identity = verifier.verify_token(token)
    except SupabaseAuthError:
        raise HTTPException(401, "로그인이 만료됐습니다. 다시 로그인해 주세요.")
    if identity.email.strip().casefold() == ADMIN_EMAIL:
        raise HTTPException(403, "관리자 계정은 전용 로그인을 사용하세요.")
    with customer.atomic():
        user = customer.resolve_supabase_user(
            identity.subject,
            identity.email,
            identity.name,
            email_verified=identity.email_verified,
        )
    return _with_admin_flag({"user": user, "csrf_token": "", "auth_method": "supabase"})


def session(request: Request, customer: CustomerStore = Depends(store)):
    bearer = _extract_bearer_token(request)
    if bearer is not None:
        return _authenticate_bearer(request, bearer, customer)
    with customer.atomic():
        value = customer.session(request.cookies.get(COOKIE))
    if not value:
        raise HTTPException(401, "로그인이 필요합니다.")
    return _with_admin_flag({**value, "auth_method": "local" if value["user"] else "anonymous"})


def actor(value=Depends(session)):
    if not value["user"]:
        raise HTTPException(401, "로그인이 필요합니다.")
    return value["user"]


def require_admin(user=Depends(actor)):
    if not is_admin_user(user):
        raise HTTPException(403, "관리자 권한이 필요합니다.")
    return user


def csrf(request: Request, value=Depends(session)):
    origin = request.headers.get("origin")
    allowed = {v.strip() for v in os.environ.get("CUSTOMER_ALLOWED_ORIGINS", DEFAULT_ORIGINS).split(",") if v.strip()}
    if origin and origin not in allowed:
        raise HTTPException(403, "허용되지 않은 요청 출처입니다.")
    if value.get("auth_method") == "supabase":
        return value
    supplied = request.headers.get("x-csrf-token", "")
    if not supplied or not hmac.compare_digest(supplied.encode(), value["csrf_token"].encode()):
        raise HTTPException(403, "요청 인증이 만료됐습니다. 새로고침 후 다시 시도하세요.")
    return value


def cookie(response: Response, token: str):
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="lax", path="/",
                        secure=os.environ.get("CUSTOMER_COOKIE_SECURE", "").lower() in {"true", "1", "yes"})


@router.get("/auth/config")
def auth_config(request: Request):
    return supabase_auth(request).public_config()


@router.get("/session")
def get_session(request: Request, response: Response, customer=Depends(store)):
    bearer = _extract_bearer_token(request)
    if bearer is not None:
        return _authenticate_bearer(request, bearer, customer)
    with customer.atomic():
        value = customer.session(request.cookies.get(COOKIE))
        if not value:
            token, value = customer.new_session(request.cookies.get(COOKIE))
            cookie(response, token)
        return _with_admin_flag({**value, "auth_method": "local" if value["user"] else "anonymous"})


def limit_auth(request, customer, email):
    # Persist counters before verification so rejected credentials cannot roll them back.
    # The Next.js proxy shares one address. Do not trust arbitrary forwarded headers;
    # account limits stay strict while the shared host budget is separately configurable.
    host = request.client.host if request.client else "unknown"
    try:
        host_limit = max(1, int(os.environ.get("CUSTOMER_AUTH_IP_LIMIT", "200")))
    except ValueError:
        host_limit = 200
    with customer.atomic():
        customer.rate_limit(f"ip:{host}", limit=host_limit)
        customer.rate_limit(f"email:{email}")


@router.post("/auth/signup", status_code=201, dependencies=[Depends(csrf)])
def signup(body: Signup, request: Request, response: Response, customer=Depends(store)):
    email = str(body.email).casefold()
    limit_auth(request, customer, email)
    if email == ADMIN_EMAIL:
        raise HTTPException(409, "이미 가입된 이메일입니다. 로그인해 주세요.")
    encoded = password_hash(body.password)
    with customer.atomic():
        if customer.db.execute("SELECT 1 FROM customer_users WHERE email=?", (email,)).fetchone():
            raise HTTPException(409, "이미 가입된 이메일입니다. 로그인해 주세요.")
        user_id = uuid.uuid4().hex
        customer.db.execute("INSERT INTO customer_users VALUES (?,?,?,?,?)", (user_id, email, body.name, encoded, now()))
        token, value = customer.new_session(request.cookies.get(COOKIE), user_id)
        cookie(response, token)
        return _with_admin_flag(value)


@router.post("/auth/login", dependencies=[Depends(csrf)])
def login(body: Credentials, request: Request, response: Response, customer=Depends(store)):
    email = str(body.email).casefold()
    limit_auth(request, customer, email)
    with customer.atomic():
        row = customer.db.execute("SELECT id,password_hash FROM customer_users WHERE email=?", (email,)).fetchone()
    dummy = "scrypt$00000000000000000000000000000000$" + "0" * 128
    has_scrypt = bool(row and row[1].startswith("scrypt$"))
    encoded = row[1] if has_scrypt else dummy
    if not password_matches(body.password, encoded) or not has_scrypt:
        raise HTTPException(401, "이메일 또는 비밀번호를 확인하세요.")
    with customer.atomic():
        token, value = customer.new_session(request.cookies.get(COOKIE), row[0])
        cookie(response, token)
        return _with_admin_flag(value)


@router.post("/auth/admin-login", dependencies=[Depends(csrf)])
def admin_login(body: AdminLogin, request: Request, response: Response, customer=Depends(store)):
    username = body.username.strip()
    limit_auth(request, customer, f"admin:{username.casefold()}")
    if not verify_admin_credentials(username, body.password):
        raise HTTPException(401, "관리자 아이디 또는 비밀번호를 확인하세요.")
    with customer.atomic():
        admin_user = ensure_admin_user(customer)
        token, value = customer.new_session(request.cookies.get(COOKIE), admin_user["id"])
        cookie(response, token)
        return {**value, "user": {**value["user"], "is_admin": True}, "auth_method": "admin"}


@router.post("/auth/logout", dependencies=[Depends(csrf)])
def logout(body: Payload, request: Request, response: Response, customer=Depends(store)):
    cookie_token = request.cookies.get(COOKIE)
    if cookie_token:
        with customer.atomic():
            customer.db.execute("DELETE FROM customer_sessions WHERE token_hash=?", (digest(cookie_token),))
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax")
    return {"ok": True}


@router.get("/transactions")
def transactions(user=Depends(actor), customer=Depends(store)):
    customer.recover()
    with customer.atomic():
        rows = customer.db.execute(
            "SELECT t.id FROM transactions t JOIN customer_details d ON d.transaction_id=t.id WHERE t.seller_id=? OR t.buyer_id=? ORDER BY d.created_at DESC", (user["id"], user["id"])
        ).fetchall()
        return {"transactions": [customer.view(customer.repo.find_by_id(row[0]), user["id"]) for row in rows]}


@router.post("/transactions", status_code=201, dependencies=[Depends(csrf)])
def create_transaction(body: TransactionInput, user=Depends(actor), customer=Depends(store)):
    with customer.atomic():
        tx = customer.service.create_transaction(user["id"], body.amount)
        tx.invite_token = secrets.token_urlsafe(32)
        customer.db.execute("UPDATE transactions SET invite_token=? WHERE id=?", (tx.invite_token, tx.id))
        stamp = now()
        customer.db.execute("INSERT INTO customer_details VALUES (?,?,?,NULL,NULL,?,?)", (tx.id, body.title, body.description, stamp, stamp))
        customer.event(tx.id, "CREATED", "판매자가 거래를 등록했어요")
        return customer.view(tx, user["id"])


@router.get("/transactions/{transaction_id}")
def get_transaction(transaction_id: str, user=Depends(actor), customer=Depends(store)):
    with customer.atomic():
        customer.transaction(transaction_id, user["id"])
    customer.recover()
    with customer.atomic():
        return customer.view(customer.transaction(transaction_id, user["id"]), user["id"])


def invited(customer, token):
    row = customer.db.execute("SELECT id FROM transactions WHERE invite_token=?", (token,)).fetchone()
    if not row:
        raise HTTPException(404, "초대 링크를 찾을 수 없습니다.")
    return customer.repo.find_by_id(row[0])


@router.get("/invitations/{token}")
def invitation(token: str, customer=Depends(store)):
    with customer.atomic():
        tx = invited(customer, token)
        row = customer.db.execute("SELECT title,description FROM customer_details WHERE transaction_id=?", (tx.id,)).fetchone()
        return {"id": tx.id, "title": row[0], "description": row[1], "amount": tx.amount, "status": tx.status.value,
                "seller_name": customer.user(tx.seller_id)["name"], "can_join": tx.status == S.WAITING_BUYER}


@router.post("/invitations/{token}/join", dependencies=[Depends(csrf)])
def join(token: str, body: RecipientInput, user=Depends(actor), customer=Depends(store)):
    with customer.atomic():
        tx = invited(customer, token)
        if tx.buyer_id == user["id"]:
            return customer.view(tx, user["id"])
        result = customer.service.join_transaction(tx.id, user["id"], token)
        if result.code == "REJECTED":
            raise HTTPException(409, result.message)
        recipient = {"name": body.recipient_name, "phone": body.recipient_phone, "postal_code": body.postal_code,
                     "address": body.address, "address_detail": body.address_detail}
        customer.db.execute("UPDATE customer_details SET recipient_json=? WHERE transaction_id=?", (json.dumps(recipient, ensure_ascii=False), tx.id))
        customer.event(tx.id, "JOINED", "구매자가 거래에 참여했어요")
        return customer.view(customer.repo.find_by_id(tx.id), user["id"])


def require_role(tx, user_id, role):
    if user_id != (tx.seller_id if role == "seller" else tx.buyer_id):
        raise HTTPException(403, "이 작업을 수행할 거래 권한이 없습니다.")


def require_result(result):
    if result.code in {"REJECTED", "WAYBILL_INVALID", "DUPLICATE_REQUEST"}:
        raise HTTPException(409, result.message or "현재 거래 상태에서 처리할 수 없습니다.")
    if result.code in {"BANK_UNAVAILABLE", "COURIER_UNAVAILABLE"}:
        raise HTTPException(503, result.message)


@router.post("/transactions/{transaction_id}/test-deposit", dependencies=[Depends(csrf)])
def test_deposit(transaction_id: str, body: Payload, user=Depends(actor), customer=Depends(store)):
    with customer.atomic():
        tx = customer.transaction(transaction_id, user["id"])
        require_role(tx, user["id"], "buyer")
        if tx.status in {S.DEPOSIT_CONFIRMED, S.WAYBILL_REGISTERED, S.PAYOUT_PROCESSING, S.COMPLETED}:
            return customer.view(tx, user["id"])
        if tx.status != S.WAITING_DEPOSIT:
            raise HTTPException(409, "입금 대기 중인 거래만 입금을 확인할 수 있습니다.")
        customer.bank.make_deposit(tx.id, tx.amount)
        result = customer.service.confirm_deposit(tx.id)
        require_result(result)
        if result.code == "DEPOSIT_CONFIRMED": customer.event(tx.id, "DEPOSIT_CONFIRMED", "테스트 은행에서 입금이 확인됐어요")
        return customer.view(customer.repo.find_by_id(tx.id), user["id"])


@router.post("/transactions/{transaction_id}/waybill", dependencies=[Depends(csrf)])
def waybill(transaction_id: str, body: WaybillInput, user=Depends(actor), customer=Depends(store)):
    with customer.atomic():
        tx = customer.transaction(transaction_id, user["id"])
        require_role(tx, user["id"], "seller")
        row = customer.db.execute("SELECT carrier,recipient_json FROM customer_details WHERE transaction_id=?", (tx.id,)).fetchone()
        if tx.waybill_no == body.waybill_no and row[0] == body.carrier:
            return customer.view(tx, user["id"])
        if tx.status != S.DEPOSIT_CONFIRMED:
            raise HTTPException(409, "입금 확인 후에만 운송장을 등록할 수 있습니다.")
        if customer.db.execute("SELECT 1 FROM customer_shipments WHERE waybill_no=?", (body.waybill_no,)).fetchone():
            raise HTTPException(409, "이미 등록된 운송장 번호입니다.")
        recipient = json.loads(row[1])
        customer.courier.add_shipment(body.waybill_no, recipient["name"])
        customer.db.execute("UPDATE customer_details SET carrier=? WHERE transaction_id=?", (body.carrier, tx.id))
    result = customer.service.register_waybill(tx.id, user["id"], body.waybill_no)
    require_result(result)
    with customer.atomic():
        customer.db.execute("UPDATE customer_details SET carrier=? WHERE transaction_id=?", (body.carrier, tx.id))
        if result.status == S.WAYBILL_REGISTERED:
            customer.event(tx.id, "WAYBILL_REGISTERED", "판매자가 테스트 운송장을 등록했어요")
        return customer.view(customer.repo.find_by_id(tx.id), user["id"])


@router.post("/transactions/{transaction_id}/confirm", dependencies=[Depends(csrf)])
def confirm(transaction_id: str, body: Payload, user=Depends(actor), customer=Depends(store)):
    with customer.atomic():
        tx = customer.transaction(transaction_id, user["id"])
        require_role(tx, user["id"], "buyer")
        if tx.status == S.COMPLETED:
            return customer.view(tx, user["id"])
    result = customer.service.confirm_purchase(tx.id, user["id"])
    require_result(result)
    with customer.atomic():
        if result.status == S.COMPLETED: customer.event(tx.id, "COMPLETED", "구매확정 및 테스트 지급이 완료됐어요")
        elif result.status == S.PAYOUT_PROCESSING: customer.event(tx.id, "PAYOUT_PROCESSING", "테스트 지급 결과를 확인하고 있어요")
        return customer.view(customer.repo.find_by_id(tx.id), user["id"])


@router.post("/transactions/{transaction_id}/cancel", dependencies=[Depends(csrf)])
def cancel(transaction_id: str, body: Payload, user=Depends(actor), customer=Depends(store)):
    with customer.atomic():
        tx = customer.transaction(transaction_id, user["id"])
        if tx.status == S.CANCELLED:
            return customer.view(tx, user["id"])
    result = customer.service.cancel_transaction(tx.id, user["id"])
    require_result(result)
    with customer.atomic():
        if result.status == S.CANCELLED:
            label = "거래 취소 및 테스트 환불이 완료됐어요" if customer.bank.query_deposit(tx.id)["found"] else "거래가 취소됐어요"
            customer.event(tx.id, "CANCELLED", label)
        elif result.status == S.REFUND_PROCESSING: customer.event(tx.id, "REFUND_PROCESSING", "테스트 환불 결과를 확인하고 있어요")
        return customer.view(customer.repo.find_by_id(tx.id), user["id"])


class CustomerReturnWaybill(Payload):
    request_id: str = Field(min_length=1, max_length=100)
    waybill_no: str = Field(min_length=1, max_length=100, pattern=r"^[A-Z0-9-]+$")


@router.post("/transactions/{transaction_id}/return-requests", dependencies=[Depends(csrf)])
def request_return(transaction_id: str, body: Payload, user=Depends(actor), customer=Depends(store)):
    service = customer.return_service
    service.repository.request_return(transaction_id, user["id"], service.clock(), service.policy)
    with customer.atomic():
        return customer.view(customer.transaction(transaction_id, user["id"]), user["id"])


@router.post("/transactions/{transaction_id}/return-approve", dependencies=[Depends(csrf)])
def approve_return(transaction_id: str, body: Payload, user=Depends(actor), customer=Depends(store)):
    service = customer.return_service
    service.repository.approve_return(transaction_id, user["id"], service.clock())
    with customer.atomic():
        return customer.view(customer.transaction(transaction_id, user["id"]), user["id"])


@router.post("/transactions/{transaction_id}/return-waybills", status_code=202, dependencies=[Depends(csrf)])
def accept_return_waybill(transaction_id: str, body: CustomerReturnWaybill, user=Depends(actor), customer=Depends(store)):
    # Authenticated wrapper of the existing QAS-01 service, not a second policy.
    customer.return_service.register_return_waybill(transaction_id, user["id"], body.request_id, body.waybill_no)
    with customer.atomic():
        return customer.view(customer.transaction(transaction_id, user["id"]), user["id"])


@router.post("/transactions/{transaction_id}/return-arrived", dependencies=[Depends(csrf)])
async def return_arrived(transaction_id: str, body: Payload, user=Depends(actor), customer=Depends(store)):
    with customer.atomic():
        tx = customer.transaction(transaction_id, user["id"])
        require_role(tx, user["id"], "seller")
    customer.return_service.mark_mock_arrived(transaction_id)
    await customer.return_service.dispatch_transfers()
    with customer.atomic():
        return customer.view(customer.transaction(transaction_id, user["id"]), user["id"])


class CustomerHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/customer"):
            return await self.app(scope, receive, send)

        started = time.perf_counter()
        status_code = 500

        async def customer_headers(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message.get("status", status_code)
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["Vary"] = "Cookie, Authorization"
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        try:
            await self.app(scope, receive, customer_headers)
        finally:
            path = scope.get("path", "")
            if path != "/api/customer/admin/overview":
                app = scope.get("app")
                metrics = getattr(getattr(app, "state", None), "request_metrics", None)
                if metrics is not None:
                    duration_ms = (time.perf_counter() - started) * 1000.0
                    metrics.record(path, scope.get("method", "GET"), status_code, duration_ms)


def install_customer_api(app):
    app.include_router(router)
    app.add_middleware(CustomerHeadersMiddleware)
