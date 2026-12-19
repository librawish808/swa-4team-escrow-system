"""Public customer demo entrypoint; technical QAS routes remain private."""

from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.main import create_app


class CustomerOnlyMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] == "http":
            path = scope["path"]
            allowed = path.startswith("/api/customer/") or (
                path == "/healthz" and scope["method"] in {"GET", "HEAD"}
            )
            if not allowed:
                response = JSONResponse(
                    {"detail": "Not found"},
                    status_code=404,
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_public_demo_app(**kwargs):
    application = create_app(**kwargs)
    application.add_middleware(CustomerOnlyMiddleware)

    @application.get("/healthz", include_in_schema=False)
    def health():
        customer = application.state.customer_store
        with customer.atomic():
            customer.db.execute("SELECT 1").fetchone()
        return {
            "status": "ok",
            "mode": "public-demo",
            "real_payments": False,
            "customer_database": getattr(customer.repo, "engine", "sqlite"),
        }

    return application


app = create_public_demo_app()
