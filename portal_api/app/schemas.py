from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from .security import check_password_policy

Role = Literal["admin", "shop_owner", "analyst", "tech"]
Status = Literal["pending", "active", "rejected", "revoked"]


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    role: Literal["shop_owner", "analyst"] = Field(description="Желаемая роль")
    justification: str = Field(min_length=10, max_length=2000, description="Обоснование желаемой роли")

    @field_validator("password")
    @classmethod
    def _policy(cls, v: str) -> str:
        err = check_password_policy(v)
        if err:
            raise ValueError(err)
        return v


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(BaseModel):
    refresh_token: str


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _policy(cls, v: str) -> str:
        err = check_password_policy(v)
        if err:
            raise ValueError(err)
        return v


class DecisionIn(BaseModel):
    reason: str | None = Field(default=None, max_length=1000, description="Причина (необязательно)")


class ApproveUserIn(BaseModel):
    role: Literal["shop_owner", "analyst"] | None = Field(default=None, description="Если не указана - желаемая роль")


class ShopIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
