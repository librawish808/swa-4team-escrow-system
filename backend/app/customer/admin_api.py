"""Admin-only endpoints for system telemetry, business KPIs, and QAS-01/02/03 runners."""
from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import Field

from ..benchmark import run_qas01, run_qas01_stress
from ..qas03_demo import run_qas03
from ..transaction.models import TransactionStatus as S
from .admin_auth import ADMIN_EMAIL
from .admin_e2e import e2e_router
from .api import CustomerRoute, Payload, csrf, require_admin, store
from .store import CustomerStore, now
from .system_monitor import RequestMetrics, _percentile, collect_system_telemetry

admin_router = APIRouter(prefix="/api/customer/admin", route_class=CustomerRoute)
admin_router.include_router(e2e_router)


class Qas1Request(Payload):
    mode: Literal["standard", "stress"] = "standard"


class Qas2Request(Payload):
    runs: int = Field(default=50, ge=5, le=200)


def _get_lock(app, name: str) -> asyncio.Lock:
    lock = getattr(app.state, name, None)
    if lock is None:
        lock = asyncio.Lock()
        setattr(app.state, name, lock)
    return lock


def run_qas02_benchmark(runs: int = 50) -> dict:
    """Run isolated QAS-02 concurrency races between register_waybill and cancel_transaction."""
    with TemporaryDirectory(prefix="qas02-") as directory:
        db_path = str(Path(directory) / "qas02.sqlite3")
        temp_store = CustomerStore(db_path)
        try:
            single_winner_count = 0
            dual_execution_count = 0
            waybill_wins = 0
            cancel_wins = 0
            latencies_ms: list[float] = []

            with ThreadPoolExecutor(max_workers=2) as pool:
                for i in range(runs):
                    waybill_no = f"WB{i:08d}"
                    with temp_store.atomic():
                        tx = temp_store.service.create_transaction("seller-qas02", 100_000)
                        temp_store.service.join_transaction(
                            tx.id, "buyer-qas02", tx.invite_token
                        )
                        temp_store.bank.make_deposit(tx.id, tx.amount)
                        temp_store.service.confirm_deposit(tx.id)
                        temp_store.courier.add_shipment(waybill_no, "buyer-qas02")

                    barrier = threading.Barrier(2)

                    def do_waybill(tx_id=tx.id, wb=waybill_no, b=barrier):
                        b.wait(timeout=10)
                        with temp_store.atomic():
                            return temp_store.service.register_waybill(
                                tx_id, "seller-qas02", wb
                            )

                    def do_cancel(tx_id=tx.id, b=barrier):
                        b.wait(timeout=10)
                        with temp_store.atomic():
                            return temp_store.service.cancel_transaction(
                                tx_id, "buyer-qas02"
                            )

                    race_started = time.perf_counter()
                    future_waybill = pool.submit(do_waybill)
                    future_cancel = pool.submit(do_cancel)
                    waybill_res = future_waybill.result(timeout=15)
                    cancel_res = future_cancel.result(timeout=15)
                    latencies_ms.append((time.perf_counter() - race_started) * 1000.0)

                    with temp_store.atomic():
                        final = temp_store.repo.find_by_id(tx.id)
                        refund_transfers = len(
                            temp_store.bank.executed_transfers(tx.id, "REFUND")
                        )

                    waybill_won = waybill_res.code == "WAYBILL_REGISTERED"
                    cancel_won = cancel_res.code == "CANCELLED"
                    if (waybill_won and cancel_won) or (
                        refund_transfers > 0 and final is not None and final.waybill_no is not None
                    ):
                        dual_execution_count += 1
                    elif (
                        final is not None
                        and final.status == S.WAYBILL_REGISTERED
                        and final.waybill_no == waybill_no
                        and refund_transfers == 0
                        and waybill_won
                        and not cancel_won
                    ):
                        single_winner_count += 1
                        waybill_wins += 1
                    elif (
                        final is not None
                        and final.status == S.CANCELLED
                        and final.waybill_no is None
                        and refund_transfers == 1
                        and cancel_won
                        and not waybill_won
                    ):
                        single_winner_count += 1
                        cancel_wins += 1

            avg_ms = round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else 0.0
            passed = single_winner_count == runs and dual_execution_count == 0
            return {
                "runs": runs,
                "single_winner_count": single_winner_count,
                "dual_execution_count": dual_execution_count,
                "waybill_wins": waybill_wins,
                "cancel_wins": cancel_wins,
                "p50_ms": round(_percentile(latencies_ms, 50), 2),
                "p95_ms": round(_percentile(latencies_ms, 95), 2),
                "p99_ms": round(_percentile(latencies_ms, 99), 2),
                "avg_ms": avg_ms,
                "max_ms": round(max(latencies_ms), 2) if latencies_ms else 0.0,
                "passed": passed,
            }
        finally:
            temp_store.close()


@admin_router.get("/overview", dependencies=[Depends(require_admin)])
def admin_overview(request: Request, customer: CustomerStore = Depends(store)):
    system = collect_system_telemetry()
    system["database_engine"] = getattr(customer.repo, "engine", "sqlite")

    status_counts = {status.value: 0 for status in S}
    total_transactions = 0
    total_volume_krw = 0
    completed_volume_krw = 0

    with customer.atomic():
        total_users = customer.db.execute(
            "SELECT COUNT(*) FROM customer_users WHERE email != ?",
            (ADMIN_EMAIL,),
        ).fetchone()[0]
        active_sessions = customer.db.execute(
            "SELECT COUNT(*) FROM customer_sessions WHERE expires_at > ? AND user_id IS NOT NULL",
            (time.time(),),
        ).fetchone()[0]
        grouped = customer.db.execute(
            "SELECT status, COUNT(*), COALESCE(SUM(amount), 0) FROM transactions GROUP BY status"
        ).fetchall()
        for status_val, cnt, vol in grouped:
            status_counts[status_val] = int(cnt)
            total_transactions += int(cnt)
            total_volume_krw += int(vol)
            if status_val == S.COMPLETED.value:
                completed_volume_krw = int(vol)

        recent_rows = customer.db.execute(
            """
            SELECT t.id, d.title, t.amount, t.status, d.created_at, d.updated_at
            FROM transactions t
            LEFT JOIN customer_details d ON d.transaction_id = t.id
            ORDER BY COALESCE(d.created_at, '') DESC, t.id DESC
            LIMIT 20
            """
        ).fetchall()

    completed_transactions = status_counts[S.COMPLETED.value]
    cancelled_transactions = status_counts[S.CANCELLED.value]
    active_transactions = (
        total_transactions - completed_transactions - cancelled_transactions
    )
    recent_transactions = [
        {
            "id": row[0],
            "title": row[1] or "(제목 없음)",
            "amount": int(row[2]),
            "status": row[3],
            "created_at": row[4],
            "updated_at": row[5],
        }
        for row in recent_rows
    ]

    metrics = getattr(request.app.state, "request_metrics", None)
    performance = (
        metrics.snapshot() if metrics is not None else RequestMetrics().snapshot()
    )

    return {
        "collected_at": now(),
        "system": system,
        "business": {
            "total_users": int(total_users),
            "active_sessions": int(active_sessions),
            "total_transactions": total_transactions,
            "completed_transactions": completed_transactions,
            "cancelled_transactions": cancelled_transactions,
            "active_transactions": active_transactions,
            "total_volume_krw": total_volume_krw,
            "completed_volume_krw": completed_volume_krw,
            "status_counts": status_counts,
            "recent_transactions": recent_transactions,
        },
        "performance": performance,
    }


@admin_router.post("/qas/1", dependencies=[Depends(require_admin), Depends(csrf)])
async def admin_run_qas01(
    request: Request,
    body: Qas1Request = Body(default_factory=Qas1Request),
):
    lock = _get_lock(request.app, "benchmark_lock")
    if lock.locked():
        raise HTTPException(409, "QAS-01 검증이 이미 실행 중입니다.")
    async with lock:
        started = time.perf_counter()
        if body.mode == "stress":
            result = await asyncio.to_thread(lambda: asyncio.run(run_qas01_stress()))
        else:
            result = await asyncio.to_thread(lambda: asyncio.run(run_qas01()))
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return {
        "qas": "QAS-01",
        "mode": body.mode,
        "passed": bool(result["passed"]),
        "elapsed_ms": elapsed_ms,
        "result": result,
    }


@admin_router.post("/qas/2", dependencies=[Depends(require_admin), Depends(csrf)])
async def admin_run_qas02(
    request: Request,
    body: Qas2Request = Body(default_factory=Qas2Request),
):
    lock = _get_lock(request.app, "qas2_lock")
    if lock.locked():
        raise HTTPException(409, "QAS-02 검증이 이미 실행 중입니다.")
    async with lock:
        started = time.perf_counter()
        result = await asyncio.to_thread(run_qas02_benchmark, body.runs)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return {
        "qas": "QAS-02",
        "passed": bool(result["passed"]),
        "elapsed_ms": elapsed_ms,
        "result": result,
    }


@admin_router.post("/qas/3", dependencies=[Depends(require_admin), Depends(csrf)])
async def admin_run_qas03(
    request: Request,
    body: Payload = Body(default_factory=Payload),
):
    lock = _get_lock(request.app, "qas3_lock")
    if lock.locked():
        raise HTTPException(409, "QAS-03 검증이 이미 실행 중입니다.")
    async with lock:
        started = time.perf_counter()
        result = await asyncio.to_thread(run_qas03)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return {
        "qas": "QAS-03",
        "passed": bool(result.get("passed")),
        "elapsed_ms": elapsed_ms,
        "result": result,
    }


def install_admin_api(app) -> None:
    app.include_router(admin_router)
