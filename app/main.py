from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.core.config import settings
from app.core.errors import AppError
from app.modules.branches.router import router as branch_router
from app.modules.payments.router import router as mock_payment_router
from app.modules.shipments.router import router as shipment_router
from app.modules.tracking.router import router as tracking_router
from app.modules.users.router import (
    admin_router,
    auth_router,
    super_admin_router,
    users_router,
)

app = FastAPI(
    title="Movexa API",
    version="0.3.0",
    description="Users, shipments, payments, public tracking, and branch operations",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError):
    headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.message},
        headers=headers,
    )


@app.get("/")
def root() -> dict[str, str]:
    return {"message": "Welcome to Movexa API!"}


@app.get("/api/health", tags=["health"])
def health():
    return {"status": "ok"}


@app.get("/index.html", include_in_schema=False)
def frontend() -> FileResponse:
    return FileResponse(Path(__file__).resolve().parents[1] / "index.html")


app.include_router(auth_router)
app.include_router(users_router)
app.include_router(admin_router)
app.include_router(super_admin_router)
app.include_router(shipment_router)
app.include_router(mock_payment_router)
app.include_router(tracking_router)
app.include_router(branch_router)
# Retain the application's /api convention alongside the Sprint 3 contract paths.
app.include_router(tracking_router, prefix="/api", include_in_schema=False)
app.include_router(branch_router, prefix="/api", include_in_schema=False)
