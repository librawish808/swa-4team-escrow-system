"""Storage/auth bridge for the existing QAS-01 return service.

Business decisions stay in app.policy / app.service. The adapter uses the SAME
customer transaction/version and QAS-03 transfer keys; no second escrow balance
or independent return-demo transaction is created.
"""
import asyncio
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from ..adapters import MockDeliveryPort
from ..domain import (Action, Decision, DecisionType, DomainError, OperationStatus,
                      PolicyContext, PolicyRequest, ReceiptStatus, timestamp, utc_now)
from ..policy import DeadlinePolicy, PolicyController
from ..reliability.policy import ALLOW, SimpleTransactionPolicy, deny
from ..service import TransactionService as ReturnService
from ..transaction.models import TransactionStatus as S

RETURN_SCHEMA = """
CREATE TABLE IF NOT EXISTS customer_returns (
    transaction_id TEXT PRIMARY KEY, requested_at TEXT NOT NULL,
    return_notice_published_at TEXT, deadline TEXT, hold_decided_at TEXT);
CREATE TABLE IF NOT EXISTS customer_return_receipts (
    id TEXT PRIMARY KEY, transaction_id TEXT NOT NULL, request_id TEXT NOT NULL,
    waybill_no TEXT NOT NULL, received_at TEXT NOT NULL, status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, next_check_at TEXT NOT NULL,
    lease_token TEXT, lease_until TEXT, UNIQUE(transaction_id, request_id));
CREATE INDEX IF NOT EXISTS customer_return_receipts_due
    ON customer_return_receipts(status, next_check_at);
"""
RECEIPT_FIELDS = ("id", "transaction_id", "request_id", "waybill_no", "received_at",
                  "status", "attempts", "next_check_at", "lease_token", "lease_until")


class CustomerReturnRepository:
    def __init__(self, store):
        self.store = store

    @contextmanager
    def write_sequence(self):
        with self.store.atomic():
            yield

    def list_ids(self):
        with self.store.atomic():
            return [r[0] for r in self.store.db.execute("SELECT transaction_id FROM customer_returns").fetchall()]

    def get(self, transaction_id):
        with self.store.atomic():
            tx = self.store.repo.find_by_id(transaction_id)
            row = self.store.db.execute("SELECT requested_at,return_notice_published_at,deadline,hold_decided_at FROM customer_returns WHERE transaction_id=?", (transaction_id,)).fetchone()
            if tx is None or row is None:
                raise DomainError("반품 거래를 찾을 수 없습니다", 404)
            receipts = self.store.db.execute("SELECT " + ",".join(RECEIPT_FIELDS) + " FROM customer_return_receipts WHERE transaction_id=? ORDER BY received_at,id", (transaction_id,)).fetchall()
            operation = None
            if tx.status in (S.PAYOUT_PROCESSING, S.COMPLETED):
                operation = {"kind": "PAYOUT", "request_key": tx.payout_request_key, "status": OperationStatus.SUCCEEDED if tx.status == S.COMPLETED else OperationStatus.UNKNOWN, "amount": tx.amount}
            elif tx.status in (S.REFUND_PROCESSING, S.CANCELLED):
                operation = {"kind": "REFUND", "request_key": tx.refund_request_key, "status": OperationStatus.SUCCEEDED if tx.status == S.CANCELLED else OperationStatus.UNKNOWN, "amount": tx.amount}
            if operation and operation["status"] != OperationStatus.SUCCEEDED:
                rejected = self.store.db.execute("SELECT status FROM customer_transfers WHERE request_key=?", (operation["request_key"],)).fetchone()
                if rejected and rejected[0] == "REJECTED":
                    operation["status"] = OperationStatus.MANUAL_REVIEW
            return {"id": tx.id, "seller_id": tx.seller_id, "buyer_id": tx.buyer_id,
                    "status": tx.status.value, "amount": tx.amount, "version": tx.version,
                    "requested_at": row[0], "return_notice_published_at": row[1],
                    "deadline": row[2], "hold_decided_at": row[3],
                    "receipts": [dict(zip(RECEIPT_FIELDS, r)) for r in receipts],
                    "operations": [operation] if operation else [], "events": []}

    def request_return(self, transaction_id, buyer_id, now, policy):
        with self.store.atomic():
            tx = self.store.transaction(transaction_id, buyer_id)
            if tx.status != S.WAYBILL_REGISTERED:
                raise DomainError("배송 등록 후 지급 전 거래만 반품을 요청할 수 있습니다")
            result = policy.evaluate(PolicyRequest("issue-" + tx.id, Action.RAISE_ISSUE, buyer_id, now),
                                    PolicyContext(now=now, transaction_version=tx.version,
                                                  transaction={"id": tx.id, "buyer_id": tx.buyer_id, "status": tx.status.value}))
            if result.verdict == DecisionType.REJECT:
                raise DomainError(result.reason, result.status_code)
            inserted = self.store.db.execute("INSERT INTO customer_returns (transaction_id,requested_at) VALUES (?,?) ON CONFLICT DO NOTHING", (tx.id, timestamp(now)))
            if inserted.rowcount:
                self.store.repo.save(tx)
                self.store.event(tx.id, "RETURN_REQUESTED", "반품 요청 접수 · 판매자 지급 보류")

    def approve_return(self, transaction_id, seller_id, now):
        with self.store.atomic():
            tx = self.store.transaction(transaction_id, seller_id)
            if tx.seller_id != seller_id:
                raise DomainError("판매자만 반품을 승인할 수 있습니다", 403)
            current = self.get(tx.id)
            if tx.status != S.WAYBILL_REGISTERED:
                raise DomainError("이미 지급·환불을 시작한 거래는 반품 승인할 수 없습니다")
            if current["deadline"] is None:
                self.store.db.execute("UPDATE customer_returns SET return_notice_published_at=?,deadline=? WHERE transaction_id=?", (timestamp(now), timestamp(DeadlinePolicy.deadline_of(now)), tx.id))
                self.store.repo.save(tx)
                self.store.event(tx.id, "RETURN_APPROVED", "반품 승인 안내 게시 · 운송장 접수 기한 시작")

    def accept_waybill(self, transaction_id, actor_id, request_id, waybill_no, clock, policy=None):
        evaluator = policy or PolicyController()
        with self.store.atomic():
            current = self.get(transaction_id)
            if current["deadline"] is None:
                raise DomainError("반품 승인 안내 후 운송장을 접수할 수 있습니다")
            now = clock()  # Same server-side persistence boundary as QAS-01.
            decision = evaluator.evaluate(PolicyRequest(request_id, Action.REGISTER_RETURN_WAYBILL, actor_id, now, payload={"waybill_no": waybill_no}), PolicyContext(now=now, transaction=current, transaction_version=current["version"], payment_held=True))
            if decision.verdict == DecisionType.REJECT:
                raise DomainError(decision.reason, decision.status_code)
            if Action.REPLAY_RETURN_WAYBILL in decision.actions:
                return decision.metadata["existing_receipt_id"]
            receipt_id = str(uuid4())
            self.store.db.execute("INSERT INTO customer_return_receipts (id,transaction_id,request_id,waybill_no,received_at,status,next_check_at) VALUES (?,?,?,?,?,'PENDING',?)", (receipt_id, transaction_id, request_id, waybill_no, timestamp(now), timestamp(now)))
            self.store.repo.save(self.store.repo.find_by_id(transaction_id))
            self.store.event(transaction_id, "RETURN_VERIFYING", "반품 운송장 접수 저장 · 지급 보류")
            return receipt_id

    def claim_once(self, snapshot, decision, now):
        with self.store.atomic():
            tx = self.store.repo.find_by_id(snapshot["id"])
            if tx.version != snapshot["version"]:
                return False
            if self.get(tx.id)["operations"] or decision == Decision.WAIT:
                return True
            if decision == Decision.HOLD:
                if snapshot["hold_decided_at"] is None:
                    self.store.db.execute("UPDATE customer_returns SET hold_decided_at=? WHERE transaction_id=?", (timestamp(now), tx.id))
                    self.store.repo.save(tx)
                return True
            # Reuse the QAS-02/03 claim. The outer transaction commits BEFORE I/O.
            return self.store.service._start_transfer(tx, decision.value) is None

    def evaluate_due_deadlines(self, now, policy, limit=1000):
        for transaction_id in self.list_ids():
            current = self.get(transaction_id)
            if current["deadline"] is not None:
                decision = policy.evaluate_return_deadline(current, now).metadata["decision"]
                self.claim_once(current, decision, now)

    def claim_receipt(self, now, lease_seconds=30):
        with self.store.atomic():
            row = self.store.db.execute("SELECT " + ",".join(RECEIPT_FIELDS) + " FROM customer_return_receipts WHERE status IN ('PENDING','UNKNOWN') AND next_check_at<=? AND (lease_until IS NULL OR lease_until<=?) ORDER BY next_check_at LIMIT 1", (timestamp(now), timestamp(now))).fetchone()
            if row is None:
                return None
            receipt = dict(zip(RECEIPT_FIELDS, row))
            token = str(uuid4())
            self.store.db.execute("UPDATE customer_return_receipts SET lease_token=?,lease_until=? WHERE id=?", (token, timestamp(now + timedelta(seconds=lease_seconds)), receipt["id"]))
            receipt.update(lease_token=token, seller_id=self.store.repo.find_by_id(receipt["transaction_id"]).seller_id)
            return receipt

    def finish_receipt(self, receipt, result, now, max_attempts, retry_seconds, policy=None):
        evaluator = policy or PolicyController()
        with self.store.atomic():
            current = self.store.db.execute("SELECT lease_token,attempts,status FROM customer_return_receipts WHERE id=?", (receipt["id"],)).fetchone()
            if current is None or current[0] != receipt["lease_token"] or current[2] not in ("PENDING", "UNKNOWN"):
                return False
            decision = evaluator.evaluate(PolicyRequest(receipt["id"], Action.EVALUATE_RETURN_SHIPMENT, None, now, payload={"shipment_result": result, "seller_id": receipt["seller_id"], "current_attempts": current[1], "max_attempts": max_attempts}), PolicyContext(now=now))
            status = decision.metadata["receipt_status"]
            self.store.db.execute("UPDATE customer_return_receipts SET status=?,attempts=?,next_check_at=?,lease_token=NULL,lease_until=NULL WHERE id=?", (status.value, decision.metadata["attempts"], timestamp(now + timedelta(seconds=retry_seconds)), receipt["id"]))
            self.store.repo.save(self.store.repo.find_by_id(receipt["transaction_id"]))
            self.store.event(receipt["transaction_id"], "RETURN_" + status.value, decision.reason)
            return True

    def mark_mock_arrived(self, transaction_id, now, policy=None):
        evaluator = policy or PolicyController()
        with self.store.atomic():
            current = self.get(transaction_id)
            decision = evaluator.evaluate(PolicyRequest("arrive-" + transaction_id, Action.MARK_RETURN_ARRIVED, None, now), PolicyContext(now=now, transaction=current, transaction_version=current["version"], payment_held=True))
            if decision.verdict == DecisionType.WAIT:
                return
            if decision.verdict == DecisionType.REJECT:
                raise DomainError(decision.reason, decision.status_code)
            self.store.db.execute("UPDATE customer_return_receipts SET status='DELIVERED' WHERE id=?", (decision.metadata["receipt_id"],))
            self.store.repo.save(self.store.repo.find_by_id(transaction_id))
            self.store.event(transaction_id, "RETURN_ARRIVED", "판매자에게 반품 도착 확인")


class CustomerReturnService(ReturnService):
    def __init__(self, store, delay_seconds=3.0, clock=utc_now):
        self.store = store
        super().__init__(CustomerReturnRepository(store), MockDeliveryPort(delay_seconds), None, clock=clock)

    async def verify_receipt(self, receipt):
        # Let the current verification finish before its DB is closed on shutdown.
        work = asyncio.create_task(super().verify_receipt(receipt))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            await work
            raise

    async def dispatch_transfers(self):
        # QAS-01 decides; QAS-03 owns the SAME principal and idempotency key.
        work = asyncio.create_task(asyncio.to_thread(self.store.recover))
        try:
            await asyncio.shield(work)
        except asyncio.CancelledError:
            await work
            raise

    def evaluate(self, transaction_id, snapshot=None):
        current = snapshot or self.repository.get(transaction_id)
        if current["deadline"] is None:
            return Decision.HOLD
        return super().evaluate(transaction_id, snapshot)

    def get_transaction_status(self, transaction_id, actor_id=None):
        current = self.repository.get(transaction_id)
        if current["deadline"] is None:
            if actor_id is not None and actor_id not in (current["seller_id"], current["buyer_id"]):
                raise DomainError("거래 참여자만 조회할 수 있습니다", 403)
            return {"id": transaction_id, "status": "RETURN_REQUESTED", "payment_held": True, "deadline": None, "receipts": [], "operations": []}
        return super().get_transaction_status(transaction_id, actor_id)


class CustomerTransactionPolicy(SimpleTransactionPolicy):
    """Pure policy: the service supplies persisted facts, never a DB handle."""
    def __init__(self):
        self.return_policy = PolicyController()

    def validate_purchase(self, tx, buyer_id):
        decision = super().validate_purchase(tx, buyer_id)
        if not decision.allowed or tx.status != S.WAYBILL_REGISTERED:
            return decision
        context = tx.return_context
        if context is None:
            return ALLOW
        current = context["transaction"]
        if current["deadline"] is None or self.return_policy.evaluate_return_deadline(current, context["now"]).metadata["decision"] != Decision.PAYOUT:
            return deny("반품 접수 또는 확인 중으로 판매자 지급이 보류되어 있습니다")
        return ALLOW
