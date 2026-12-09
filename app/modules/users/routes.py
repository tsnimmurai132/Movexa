"""Routes for registering new users."""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.modules.users.deps import get_auth_service
from app.modules.users.models import User
from app.modules.users.schemas import RegisterIn, UserOut
from app.modules.users.service import AuthService

router = APIRouter()


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(
    data: RegisterIn, service: Annotated[AuthService, Depends(get_auth_service)]
) -> User:
    """Create a customer account and return its public profile."""
    return service.register_customer(data)
