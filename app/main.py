from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.errors import AppError
from app.modules.users.router import (
    admin_router,
    auth_router,
    super_admin_router,
    users_router,
)

app = FastAPI(
    title="Movexa API",
    version="0.1.0",
    description="Sprint 1: user management",
)

app.add_middleware(
    CORSMiddleware,
    # Local file pages send Origin: null. Keep configured frontend origins too.
    allow_origins=[
        "null",
        *[
            origin.strip()
            for origin in settings.cors_origins.split(",")
            if origin.strip()
        ],
    ],
    allow_origin_regex=r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?",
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


app.include_router(auth_router)
app.include_router(users_router)
app.include_router(admin_router)
app.include_router(super_admin_router)
