import enum
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.modules.users.models import Role

FullName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)
]
Phone = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 ]{7,20}$")
]
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
Region = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Department = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
LicenseNumber = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]
Address = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]


class StaffRole(str, enum.Enum):
    BRANCH_MANAGER = "BRANCH_MANAGER"
    DRIVER = "DRIVER"


class UserDTO(BaseModel):
    """Account data shared by the use cases in the Sprint 1 diagram."""

    full_name: FullName
    email: EmailStr
    phone: Phone
    password: Password = Field(repr=False)
    region: Region | None = None
    branch_id: int | None = Field(default=None, gt=0)


class RegisterIn(UserDTO):
    address: Address | None = None


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(repr=False)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: Role


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    full_name: str
    email: EmailStr
    phone: str
    role: Role
    branch_id: int | None
    region: str | None
    status: str
    created_at: datetime
    access_level: str | None = None
    department: str | None = None
    license_number: str | None = None
    address: str | None = None


class ProfileUpdateIn(BaseModel):
    full_name: FullName | None = None
    phone: Phone | None = None
    region: Region | None = None
    address: Address | None = None
    department: Department | None = None
    license_number: LicenseNumber | None = None


class StaffCreateIn(UserDTO):
    role: StaffRole
    branch_id: int = Field(gt=0)
    department: Department | None = None
    license_number: LicenseNumber | None = None


class AdminCreateIn(UserDTO):
    department: Department | None = None


class StaffUpdateIn(BaseModel):
    role: StaffRole | None = None
    branch_id: int | None = Field(default=None, gt=0)
    region: Region | None = None
    department: Department | None = None
    license_number: LicenseNumber | None = None
