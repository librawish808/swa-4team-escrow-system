"""Isolated admin-only E2E test session endpoints for QAS-01, QAS-02, and QAS-03."""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import Field

from ..adapters import MockBankPort, MockDeliveryPort
from ..domain import Decision, DomainError
from ..external.errors import ExternalCallError
from ..external.mock_bank import BankFault
from ..invariants import InvariantChecker
from ..qas03_demo import DemoRuntime
from ..repository import SqlTransactionRepository
from ..service import TransactionService
from ..transaction.models import TransactionStatus as S
from ..transaction.service import TransactionNotFound
from .api import CustomerRoute, Payload, csrf, require_admin
from .store import CustomerStore
from .system_monitor import _percentile

TTL_SECONDS = 300.0
MAX_SESSIONS = 8
SESSION_NOT_FOUND_DETAIL = "E2E 테스트 세션을 찾을 수 없거나 만료되었습니다."

e2e_router = APIRouter(
    prefix="/e2e",
    route_class=CustomerRoute,
    dependencies=[Depends(require_admin), Depends(csrf)],
)


class Qas1E2EInitRequest(Payload):
    runs: int = Field(default=30, ge=5, le=1000)


class Qas1E2EWaybillRequest(Payload):
    transaction_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)


class Qas2E2EInitRequest(Payload):
    runs: int = Field(default=20, ge=5, le=100)


class Qas2E2EWaybillRequest(Payload):
    transaction_id: str = Field(min_length=1, max_length=128)
    waybill_no: str = Field(min_length=1, max_length=128)


class Qas2E2ECancelRequest(Payload):
    transaction_id: str = Field(min_length=1, max_length=128)


class Qas3E2EInitRequest(Payload):
    runs: int = Field(default=20, ge=5, le=100)


class Qas3E2EConfirmRequest(Payload):
    transaction_id: str = Field(min_length=1, max_length=128)
    fault: Literal["RESPONSE_LOST", "DOWN"] = "RESPONSE_LOST"


@dataclass
class BaseE2ESession:
    session_id: str
    qas_type: Literal["qas1", "qas2", "qas3"]
    runs: int
    temp_dir: TemporaryDirectory
    created_at: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)
    _state_lock: threading.Lock = field(default_factory=threading.Lock)
    _cond: threading.Condition = field(init=False)
    _in_flight: int = 0
    _closed: bool = False

    def __post_init__(self) -> None:
        self._cond = threading.Condition(self._state_lock)

    def acquire_use(self) -> bool:
        with self._cond:
            if self._closed:
                return False
            self._in_flight += 1
            return True

    def release_use(self) -> None:
        with self._cond:
            self._in_flight = max(0, self._in_flight - 1)
            if self._in_flight == 0:
                self._cond.notify_all()

    def begin_finalize(self) -> None:
        with self._cond:
            self._closed = True
            while self._in_flight > 0:
                self._cond.wait(timeout=1.0)

    def _close_resources(self) -> None:
        pass

    def close(self) -> None:
        self.begin_finalize()
        try:
            self._close_resources()
        finally:
            self.temp_dir.cleanup()


@dataclass
class Qas1E2ESession(BaseE2ESession):
    repo: SqlTransactionRepository = field(kw_only=True)
    service: TransactionService = field(kw_only=True)
    deadline: datetime = field(kw_only=True)
    now: datetime = field(kw_only=True)
    transaction_ids: list[str] = field(default_factory=list)
    snapshots: dict[str, dict[str, Any]] = field(default_factory=dict)
    receipts: list[dict[str, Any]] = field(default_factory=list)

    def _close_resources(self) -> None:
        self.repo.close()


@dataclass
class Qas2E2ESession(BaseE2ESession):
    store: CustomerStore = field(kw_only=True)
    seller_id: str = "seller-e2e"
    buyer_id: str = "buyer-e2e"
    cases: list[dict[str, str]] = field(default_factory=list)

    def _close_resources(self) -> None:
        self.store.close()


@dataclass
class Qas3E2ESession(BaseE2ESession):
    rt: DemoRuntime = field(kw_only=True)
    transaction_ids: list[str] = field(default_factory=list)

    def _close_resources(self) -> None:
        self.rt.system.shutdown()


class E2ESessionManager:
    """Thread-safe in-memory registry for isolated E2E test sessions."""

    def __init__(
        self,
        ttl_seconds: float = TTL_SECONDS,
        max_sessions: int = MAX_SESSIONS,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self._lock = threading.Lock()
        self._sessions: dict[str, BaseE2ESession] = {}

    def _pop_expired_locked(self, now: float) -> list[BaseE2ESession]:
        expired_ids = [
            sid
            for sid, session in sorted(
                self._sessions.items(), key=lambda item: item[1].created_at
            )
            if (now - session.created_at) >= self.ttl_seconds
        ]
        return [self._sessions.pop(sid) for sid in expired_ids]

    @staticmethod
    def _close_all(sessions: list[BaseE2ESession]) -> None:
        for session in sessions:
            try:
                session.close()
            except Exception:
                pass

    def ensure_capacity(self) -> None:
        with self._lock:
            expired = self._pop_expired_locked(time.monotonic())
            full = len(self._sessions) >= self.max_sessions
        self._close_all(expired)
        if full:
            raise HTTPException(
                429,
                "활성 E2E 테스트 세션 수가 최대치에 도달했습니다. 잠시 후 다시 시도하세요.",
            )

    def register(self, session: BaseE2ESession) -> None:
        expired: list[BaseE2ESession] = []
        registered = False
        with self._lock:
            expired = self._pop_expired_locked(time.monotonic())
            if len(self._sessions) < self.max_sessions:
                self._sessions[session.session_id] = session
                registered = True
        self._close_all(expired)
        if not registered:
            session.close()
            raise HTTPException(
                429,
                "활성 E2E 테스트 세션 수가 최대치에 도달했습니다. 잠시 후 다시 시도하세요.",
            )

    @contextmanager
    def use(self, session_id: str, qas_type: Literal["qas1", "qas2", "qas3"]):
        with self._lock:
            expired = self._pop_expired_locked(time.monotonic())
            session = self._sessions.get(session_id)
            acquired = (
                session is not None
                and session.qas_type == qas_type
                and session.acquire_use()
            )
        self._close_all(expired)
        if not acquired or session is None:
            raise HTTPException(404, SESSION_NOT_FOUND_DETAIL)
        try:
            yield session
        finally:
            session.release_use()

    def pop_for_finalize(
        self, session_id: str, qas_type: Literal["qas1", "qas2", "qas3"]
    ) -> BaseE2ESession:
        with self._lock:
            expired = self._pop_expired_locked(time.monotonic())
            session = self._sessions.get(session_id)
            if session is not None and session.qas_type == qas_type:
                self._sessions.pop(session_id, None)
            else:
                session = None
        self._close_all(expired)
        if session is None:
            raise HTTPException(404, SESSION_NOT_FOUND_DETAIL)
        session.begin_finalize()
        return session

    def clear_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        self._close_all(sessions)


_manager = E2ESessionManager()


# ---------------- QAS-01 ----------------
@e2e_router.post("/qas1/init")
def e2e_qas1_init(body: Qas1E2EInitRequest = Body(default_factory=Qas1E2EInitRequest)):
    _manager.ensure_capacity()
    session_id = uuid.uuid4().hex
    temp_dir = TemporaryDirectory(prefix="e2e-qas1-")
    repo: SqlTransactionRepository | None = None
    try:
        db_path = str(Path(temp_dir.name) / "qas1.sqlite3")
        repo = SqlTransactionRepository(db_path)
        deadline = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)
        controlled_now = deadline - timedelta(milliseconds=50)

        session = Qas1E2ESession(
            session_id=session_id,
            qas_type="qas1",
            runs=body.runs,
            temp_dir=temp_dir,
            repo=repo,
            service=None,  # type: ignore[arg-type]
            deadline=deadline,
            now=controlled_now,
        )
        session.service = TransactionService(
            repo,
            MockDeliveryPort(delay_seconds=0.15),
            MockBankPort(repo),
            clock=lambda s=session: s.now,
        )

        for _ in range(body.runs):
            tx_id = repo.create_approved_return(deadline - timedelta(hours=72))
            with repo.connection(write=True) as db:
                db.execute(
                    "UPDATE transactions SET buyer_id = ? WHERE id = ?",
                    ("buyer-e2e", tx_id),
                )
            stale = repo.get(tx_id)
            session.transaction_ids.append(tx_id)
            session.snapshots[tx_id] = stale
    except Exception:
        if repo is not None:
            repo.close()
        temp_dir.cleanup()
        raise

    _manager.register(session)
    return {
        "session_id": session.session_id,
        "runs": session.runs,
        "transaction_ids": list(session.transaction_ids),
    }


@e2e_router.post("/qas1/{session_id}/waybill")
def e2e_qas1_waybill(session_id: str, body: Qas1E2EWaybillRequest):
    with _manager.use(session_id, "qas1") as session:
        assert isinstance(session, Qas1E2ESession)
        started = time.perf_counter()
        with session.lock:
            try:
                session.service.register_return_waybill(
                    body.transaction_id, "buyer-e2e", body.request_id, "VALID-001"
                )
            except DomainError as exc:
                raise HTTPException(exc.status_code, str(exc)) from exc
            receipt = session.repo.claim_receipt(session.now)
            if receipt is not None:
                session.receipts.append(receipt)
        server_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "transaction_id": body.transaction_id,
            "accepted": True,
            "server_ms": server_ms,
        }


def _finalize_qas1_sync(session: Qas1E2ESession) -> dict:
    try:
        session.now = session.deadline
        elapsed_ms: list[float] = []
        per_case_ms: list[float] = []
        holds = 0

        deadline_started = time.perf_counter()
        for tx_id in session.transaction_ids:
            stale = session.snapshots[tx_id]
            case_started = time.perf_counter()
            decision = session.service.evaluate(tx_id, snapshot=stale)
            finished = time.perf_counter()
            elapsed_ms.append((finished - deadline_started) * 1000.0)
            per_case_ms.append((finished - case_started) * 1000.0)
            if decision == Decision.HOLD:
                holds += 1

        async def _verify_and_dispatch() -> None:
            if session.receipts:
                await asyncio.gather(
                    *(
                        session.service.verify_receipt(receipt)
                        for receipt in session.receipts
                    )
                )
            await session.service.dispatch_transfers()

        asyncio.run(_verify_and_dispatch())

        instructions = sum(
            op["kind"] == "PAYOUT"
            for tx_id in session.transaction_ids
            for op in session.repo.get(tx_id)["operations"]
        )
        transfers = session.repo.transfer_count("PAYOUT")
        invariants = InvariantChecker.verify_database(session.repo)
        max_decision_ms = round(max(elapsed_ms), 3) if elapsed_ms else 0.0
        passed = (
            instructions == 0
            and transfers == 0
            and holds == session.runs
            and max_decision_ms <= 200.0
            and invariants.passed
        )
        return {
            "qas": "QAS-01",
            "runs": session.runs,
            "hold_decisions": holds,
            "payout_instructions": instructions,
            "payout_transfers": transfers,
            "max_decision_ms": max_decision_ms,
            "p50_ms": round(_percentile(per_case_ms, 50), 3),
            "p95_ms": round(_percentile(per_case_ms, 95), 3),
            "p99_ms": round(_percentile(per_case_ms, 99), 3),
            "invariants_passed": invariants.passed,
            "invariant_violations": list(invariants.violations),
            "passed": passed,
        }
    finally:
        session.close()


@e2e_router.post("/qas1/{session_id}/finalize")
def e2e_qas1_finalize(
    session_id: str,
    _body: Payload = Body(default_factory=Payload),
):
    session = _manager.pop_for_finalize(session_id, "qas1")
    assert isinstance(session, Qas1E2ESession)
    return _finalize_qas1_sync(session)


# ---------------- QAS-02 ----------------
@e2e_router.post("/qas2/init")
def e2e_qas2_init(body: Qas2E2EInitRequest = Body(default_factory=Qas2E2EInitRequest)):
    _manager.ensure_capacity()
    session_id = uuid.uuid4().hex
    temp_dir = TemporaryDirectory(prefix="e2e-qas2-")
    temp_store: CustomerStore | None = None
    try:
        db_path = str(Path(temp_dir.name) / "qas2.sqlite3")
        temp_store = CustomerStore(db_path)
        seller_id = "seller-e2e"
        buyer_id = "buyer-e2e"
        cases: list[dict[str, str]] = []
        with temp_store.atomic():
            for i in range(body.runs):
                waybill_no = f"E2E-WB-{i:04d}"
                tx = temp_store.service.create_transaction(seller_id, 100_000)
                temp_store.service.join_transaction(tx.id, buyer_id, tx.invite_token)
                temp_store.bank.make_deposit(tx.id, tx.amount)
                temp_store.service.confirm_deposit(tx.id)
                temp_store.courier.add_shipment(waybill_no, buyer_id)
                cases.append({"transaction_id": tx.id, "waybill_no": waybill_no})

        session = Qas2E2ESession(
            session_id=session_id,
            qas_type="qas2",
            runs=body.runs,
            temp_dir=temp_dir,
            store=temp_store,
            seller_id=seller_id,
            buyer_id=buyer_id,
            cases=cases,
        )
    except Exception:
        if temp_store is not None:
            temp_store.close()
        temp_dir.cleanup()
        raise

    _manager.register(session)
    return {
        "session_id": session.session_id,
        "runs": session.runs,
        "cases": list(session.cases),
    }


@e2e_router.post("/qas2/{session_id}/waybill")
def e2e_qas2_waybill(session_id: str, body: Qas2E2EWaybillRequest):
    with _manager.use(session_id, "qas2") as session:
        assert isinstance(session, Qas2E2ESession)
        started = time.perf_counter()
        with session.store.atomic():
            try:
                res = session.store.service.register_waybill(
                    body.transaction_id, session.seller_id, body.waybill_no
                )
            except TransactionNotFound as exc:
                raise HTTPException(404, "거래를 찾을 수 없습니다.") from exc
        server_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "transaction_id": body.transaction_id,
            "action": "waybill",
            "won": res.code == "WAYBILL_REGISTERED",
            "code": res.code,
            "status": res.status.value,
            "server_ms": server_ms,
        }


@e2e_router.post("/qas2/{session_id}/cancel")
def e2e_qas2_cancel(session_id: str, body: Qas2E2ECancelRequest):
    with _manager.use(session_id, "qas2") as session:
        assert isinstance(session, Qas2E2ESession)
        started = time.perf_counter()
        with session.store.atomic():
            try:
                res = session.store.service.cancel_transaction(
                    body.transaction_id, session.buyer_id
                )
            except TransactionNotFound as exc:
                raise HTTPException(404, "거래를 찾을 수 없습니다.") from exc
        server_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "transaction_id": body.transaction_id,
            "action": "cancel",
            "won": res.code == "CANCELLED",
            "code": res.code,
            "status": res.status.value,
            "server_ms": server_ms,
        }


@e2e_router.post("/qas2/{session_id}/finalize")
def e2e_qas2_finalize(
    session_id: str,
    _body: Payload = Body(default_factory=Payload),
):
    session = _manager.pop_for_finalize(session_id, "qas2")
    assert isinstance(session, Qas2E2ESession)
    try:
        single_winner_count = 0
        dual_execution_count = 0
        waybill_wins = 0
        cancel_wins = 0

        with session.store.atomic():
            for case in session.cases:
                tx_id = case["transaction_id"]
                expected_wb = case["waybill_no"]
                final = session.store.repo.find_by_id(tx_id)
                refund_transfers = len(
                    session.store.bank.executed_transfers(tx_id, "REFUND")
                )
                if (
                    (
                        refund_transfers > 0
                        and final is not None
                        and final.waybill_no is not None
                    )
                    or refund_transfers > 1
                    or (
                        final is not None
                        and final.status == S.WAYBILL_REGISTERED
                        and refund_transfers > 0
                    )
                    or (
                        final is not None
                        and final.status == S.CANCELLED
                        and final.waybill_no is not None
                    )
                ):
                    dual_execution_count += 1
                elif (
                    final is not None
                    and final.status == S.WAYBILL_REGISTERED
                    and final.waybill_no == expected_wb
                    and refund_transfers == 0
                ):
                    single_winner_count += 1
                    waybill_wins += 1
                elif (
                    final is not None
                    and final.status == S.CANCELLED
                    and final.waybill_no is None
                    and refund_transfers == 1
                ):
                    single_winner_count += 1
                    cancel_wins += 1

        passed = single_winner_count == session.runs and dual_execution_count == 0
        return {
            "qas": "QAS-02",
            "runs": session.runs,
            "single_winner_count": single_winner_count,
            "dual_execution_count": dual_execution_count,
            "waybill_wins": waybill_wins,
            "cancel_wins": cancel_wins,
            "passed": passed,
        }
    finally:
        session.close()


# ---------------- QAS-03 ----------------
@e2e_router.post("/qas3/init")
def e2e_qas3_init(body: Qas3E2EInitRequest = Body(default_factory=Qas3E2EInitRequest)):
    _manager.ensure_capacity()
    session_id = uuid.uuid4().hex
    temp_dir = TemporaryDirectory(prefix="e2e-qas3-")
    rt: DemoRuntime | None = None
    try:
        db_path = str(Path(temp_dir.name) / "qas3.sqlite3")
        rt = DemoRuntime(db_path, timeout_millis=50, job_interval_seconds=60.0)
        rt.system.job.stop()
        transaction_ids = [
            rt.create_transaction("WAYBILL_REGISTERED")["id"]
            for _ in range(body.runs)
        ]
        session = Qas3E2ESession(
            session_id=session_id,
            qas_type="qas3",
            runs=body.runs,
            temp_dir=temp_dir,
            rt=rt,
            transaction_ids=transaction_ids,
        )
    except Exception:
        if rt is not None:
            rt.system.shutdown()
        temp_dir.cleanup()
        raise

    _manager.register(session)
    return {
        "session_id": session.session_id,
        "runs": session.runs,
        "transaction_ids": list(session.transaction_ids),
    }


@e2e_router.post("/qas3/{session_id}/confirm")
def e2e_qas3_confirm(session_id: str, body: Qas3E2EConfirmRequest):
    with _manager.use(session_id, "qas3") as session:
        assert isinstance(session, Qas3E2ESession)
        started = time.perf_counter()
        with session.lock:
            session.rt.set_bank_fault(BankFault(body.fault))
            try:
                res = session.rt.confirm_purchase(body.transaction_id)
                status = res["status"]
            except TransactionNotFound as exc:
                raise HTTPException(404, "거래를 찾을 수 없습니다.") from exc
            except ExternalCallError:
                tx = session.rt.system.repository.find_by_id(body.transaction_id)
                if tx is None:
                    raise HTTPException(404, "거래를 찾을 수 없습니다.")
                status = tx.status.value
        server_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "transaction_id": body.transaction_id,
            "fault": body.fault,
            "status": status,
            "server_ms": server_ms,
        }


@e2e_router.post("/qas3/{session_id}/finalize")
def e2e_qas3_finalize(
    session_id: str,
    _body: Payload = Body(default_factory=Payload),
):
    session = _manager.pop_for_finalize(session_id, "qas3")
    assert isinstance(session, Qas3E2ESession)
    try:
        with session.lock:
            session.rt.set_bank_fault(BankFault.NONE)
            session.rt.run_recovery_now()
            state = session.rt.state()
            tx_ids = set(session.transaction_ids)
            tx_map = {
                tx["id"]: tx for tx in state["transactions"] if tx["id"] in tx_ids
            }
            completed_count = sum(
                1
                for tx_id in session.transaction_ids
                if tx_map.get(tx_id, {}).get("status") == S.COMPLETED.value
            )
            executed_counts = [
                len(session.rt.bank.executed_transfers(tx_id, "PAYOUT"))
                for tx_id in session.transaction_ids
            ]
            duplicate_payouts = sum(max(0, count - 1) for count in executed_counts)
            missing_payouts = sum(1 for count in executed_counts if count == 0)

        passed = (
            completed_count == session.runs
            and duplicate_payouts == 0
            and missing_payouts == 0
        )
        return {
            "qas": "QAS-03",
            "runs": session.runs,
            "completed_count": completed_count,
            "duplicate_payouts": duplicate_payouts,
            "passed": passed,
        }
    finally:
        session.close()
