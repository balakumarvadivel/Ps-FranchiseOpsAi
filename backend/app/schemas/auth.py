from typing import Optional
from pydantic import BaseModel, EmailStr, Field, field_validator


MAX_PASSWORD_BYTES = 72


def _validate_password_bytes(value: str) -> str:
    if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must not exceed {MAX_PASSWORD_BYTES} UTF-8 bytes")
    return value


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(..., min_length=8)
    role: str = Field(..., description="admin | regional_manager | outlet_manager")
    outlet_id: Optional[int] = None
    region: Optional[str] = Field(None, description="Required for regional_manager role")

    @field_validator("password")
    @classmethod
    def _check_password_bytes(cls, v: str) -> str:
        return _validate_password_bytes(v)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(..., min_length=8)

    @field_validator("new_password")
    @classmethod
    def _check_new_password_bytes(cls, v: str) -> str:
        return _validate_password_bytes(v)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: "UserOut"


class UserOut(BaseModel):
    id: int
    full_name: str
    email: EmailStr
    role: str
    outlet_id: Optional[int] = None
    region: Optional[str] = None

    class Config:
        from_attributes = True


TokenResponse.model_rebuild()
