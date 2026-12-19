"""HTTP API with injectable authentication, QAS-02 conflict routes, and QAS-01 reliability routes."""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path as FilePath
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app import transaction_service as service
from app.adapters import MockBankPort, MockDeliveryPort
from app.benchmark import run_qas01, run_qas01_stress
from app.customer.admin_api import install_admin_api
from app.customer.api import install_customer_api
from app.customer.store import CustomerStore
from app.customer.supabase_auth import SupabaseAuthVerifier
from app.customer.system_monitor import RequestMetrics
from app.domain import DomainError
from app.external_ports import ExternalPort
from app.repository import SqlTransactionRepository
from app.runner import DeadlineRecoveryRunner
from app.service import TransactionService
from app.waybill_writer import WaybillWriter


def current_actor() -> int:
    raise HTTPException(503, "Authentication adapter is not configured")


def external_port() -> ExternalPort:
    raise HTTPException(503, "Bank/carrier adapter is not configured")


class OperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, strict=True, examples=[1])


class WaybillRequest(OperationRequest):
    waybill_no: str = Field(
        min_length=1, max_length=100, pattern=r"\S", examples=["TEST123"]
    )


class OperationResponse(BaseModel):
    id: int
    status: str
    version: int
    amount: int
    external_result: str
    recovery_required: bool
    idempotency_key: str


class DemoTransaction(BaseModel):
    deadline_in_seconds: float = Field(default=15, ge=1, le=300)


class ReturnWaybill(BaseModel):
    actor_id: str = Field(min_length=1, max_length=100)
    request_id: str = Field(min_length=1, max_length=100)
    waybill_no: str = Field(min_length=1, max_length=100, pattern=r"^[A-Z0-9-]+$")


def create_app(
    actor_dependency=current_actor,
    *,
    database_path=None,
    customer_database_path=None,
    customer_postgres_config=None,
    customer_postgres_schema=None,
    carrier_delay_seconds=3.0,
    supabase_verifier=None,
    customer_return_runner_enabled=True,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        path = database_path or os.environ.get(
            "ESCROW_DB_PATH",
            str(FilePath(__file__).resolve().parents[1] / "data" / "escrow.sqlite3"),
        )
        repository = SqlTransactionRepository(path)
        qas01_service = TransactionService(
            repository,
            MockDeliveryPort(carrier_delay_seconds),
            MockBankPort(repository),
        )
        runner = DeadlineRecoveryRunner(qas01_service)
        customer_path = customer_database_path or os.environ.get("CUSTOMER_DB_PATH")
        if customer_path is None:
            # Existing QAS tests inject their own database; keep customer startup
            # recovery away from a developer's real customer database as well.
            customer_path = (
                (
                    ":memory:"
                    if database_path == ":memory:"
                    else f"{database_path}.customers"
                )
                if database_path is not None
                else str(
                    FilePath(__file__).resolve().parents[1]
                    / "data"
                    / "customer.sqlite3"
                )
            )
        postgres_config = customer_postgres_config or (
            os.environ.get("CUSTOMER_POSTGRES_CONFIG")
            if customer_database_path is None and database_path is None
            else None
        )
        if postgres_config:
            from app.customer.postgres import (
                PostgresTransactionRepository,
                load_settings,
            )

            customer_store = CustomerStore(repository=PostgresTransactionRepository(
                load_settings(postgres_config),
                schema=customer_postgres_schema or os.environ.get("CUSTOMER_POSTGRES_SCHEMA", "escrow_customer"),
            ))
        else:
            customer_store = CustomerStore(str(customer_path))
        customer_store.return_service.delivery = MockDeliveryPort(carrier_delay_seconds)
        customer_return_runner = DeadlineRecoveryRunner(customer_store.return_service, transfer_interval=2.0)
        app.state.customer_return_runner = customer_return_runner
        app.state.customer_store = customer_store
        app.state.service = qas01_service
        app.state.benchmark_lock = asyncio.Lock()
        app.state.qas2_lock = asyncio.Lock()
        app.state.qas3_lock = asyncio.Lock()
        app.state.waybill_writer = WaybillWriter()
        await runner.start()
        if customer_return_runner_enabled:
            await customer_return_runner.start()
        try:
            yield
        finally:
            await app.state.waybill_writer.close()
            await customer_return_runner.stop()
            await runner.stop()
            repository.close()
            customer_store.close()

    app = FastAPI(title="Escrow transaction API", lifespan=lifespan)
    app.state.request_metrics = RequestMetrics()
    app.state.supabase_auth = (
        supabase_verifier
        if supabase_verifier is not None
        else SupabaseAuthVerifier.from_env()
    )
    install_customer_api(app)
    install_admin_api(app)

    @app.exception_handler(service.TransactionConflict)
    async def conflict_handler(request, exc):
        return JSONResponse(
            status_code=409,
            content={"detail": "거래 상태·버전 또는 요청 권한을 확인하세요."},
        )

    @app.exception_handler(psycopg.Error)
    async def database_error_handler(request, exc):
        # A commit may have succeeded. Do not expose SQL or encourage blind retry.
        return JSONResponse(
            status_code=503,
            content={
                "detail": "DB 처리 결과를 확인할 수 없습니다. 재요청 전에 거래 상태를 확인하세요."
            },
        )

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, error: DomainError):
        return JSONResponse(
            status_code=error.status_code, content={"detail": str(error)}
        )

    @app.get("/")
    def root():
        return {"message": "Backend running"}

    # --- QAS-02 routes (from main) ---
    @app.post(
        "/transactions/{transaction_id}/waybill",
        response_model=OperationResponse,
        responses={
            202: {"description": "처리 중: 복구 확인 필요"},
            409: {"description": "거래 충돌"},
        },
    )
    def waybill(
        transaction_id: Annotated[int, Path(ge=1)],
        body: WaybillRequest,
        actor: Annotated[int, Depends(actor_dependency)],
        port: Annotated[ExternalPort, Depends(external_port)],
    ):
        result = service.register_waybill(
            transaction_id, body.version, actor, body.waybill_no, port
        )
        return (
            JSONResponse(status_code=202, content=result)
            if result["recovery_required"]
            else result
        )

    @app.post(
        "/transactions/{transaction_id}/cancel",
        response_model=OperationResponse,
        responses={
            202: {"description": "처리 중: 복구 확인 필요"},
            409: {"description": "거래 충돌"},
        },
    )
    def cancel(
        transaction_id: Annotated[int, Path(ge=1)],
        body: OperationRequest,
        actor: Annotated[int, Depends(actor_dependency)],
        port: Annotated[ExternalPort, Depends(external_port)],
    ):
        result = service.cancel_transaction(transaction_id, body.version, actor, port)
        return (
            JSONResponse(status_code=202, content=result)
            if result["recovery_required"]
            else result
        )

    # --- QAS-01 reliability & return deadline routes ---
    @app.get("/api/transactions")
    def list_transactions(request: Request):
        qas01_service = request.app.state.service
        return [
            qas01_service.get_transaction_status(i)
            for i in qas01_service.repository.list_ids()
        ]

    @app.post("/api/demo/transactions", status_code=201)
    def create_demo_transaction(body: DemoTransaction, request: Request):
        qas01_service = request.app.state.service
        notice_at = (
            qas01_service.clock()
            + timedelta(seconds=body.deadline_in_seconds)
            - timedelta(hours=72)
        )
        transaction_id = qas01_service.repository.create_approved_return(notice_at)
        return qas01_service.get_transaction_status(transaction_id)

    @app.get("/api/transactions/{transaction_id}")
    def get_transaction(transaction_id: str, actor_id: str, request: Request):
        return request.app.state.service.get_transaction_status(
            transaction_id, actor_id
        )

    @app.post("/api/transactions/{transaction_id}/return-waybills", status_code=202)
    async def register_waybill(
        transaction_id: str, body: ReturnWaybill, request: Request
    ):
        qas01_service = request.app.state.service

        def accept_and_encode():
            result = qas01_service.register_return_waybill_and_get_status(
                transaction_id, body.actor_id, body.request_id, body.waybill_no
            )
            # The service already returns JSON primitives. Encode once in the
            # worker instead of recursively walking them again on the event loop.
            return JSONResponse(status_code=202, content=result)

        # Amortize executor handoffs; each callback still commits independently
        # and reads the server clock only after acquiring its SQLite write lock.
        return await request.app.state.waybill_writer.submit(accept_and_encode)

    @app.post("/api/demo/transactions/{transaction_id}/arrive")
    def mock_return_arrival(transaction_id: str, request: Request):
        qas01_service = request.app.state.service
        qas01_service.mark_mock_arrived(transaction_id)
        return qas01_service.get_transaction_status(transaction_id)

    @app.post("/api/demo/qas-01")
    async def benchmark(request: Request):
        lock = request.app.state.benchmark_lock
        if lock.locked():
            raise DomainError("100건 검증이 이미 실행 중입니다.")
        async with lock:
            return await asyncio.to_thread(lambda: asyncio.run(run_qas01()))

    @app.post("/api/demo/qas-01/stress")
    async def benchmark_stress(request: Request):
        lock = request.app.state.benchmark_lock
        if lock.locked():
            raise DomainError("검증이 이미 실행 중입니다.")
        async with lock:
            return await asyncio.to_thread(lambda: asyncio.run(run_qas01_stress()))

    return app


app = create_app()


# QAS-03 가용성·장애 복구 데모 API (/api/qas-03/...)
from .qas03_api import router as qas03_router

app.include_router(qas03_router)
