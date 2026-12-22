import re
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from . import config

_ph = PasswordHasher()
_DUMMY_HASH = _ph.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Всегда выполняет проверку хеша (в т.ч. для несуществующего пользователя) - выравнивает время ответа."""
    try:
        return _ph.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, InvalidHashError):
        return False


def check_password_policy(password: str) -> str | None:
    if len(password) < 8:
        return "Пароль должен быть не короче 8 символов"
    if not re.search(r"[A-Za-zА-Яа-я]", password) or not re.search(r"\d", password):
        return "Пароль должен содержать буквы и цифры"
    return None


def _token(user_id: int, role: str, kind: str, ttl: timedelta) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user_id), "role": role, "type": kind, "iat": now, "exp": now + ttl},
                      config.JWT_SECRET, algorithm=config.JWT_ALGORITHM)


def create_tokens(user_id: int, role: str) -> dict:
    return {
        "access_token": _token(user_id, role, "access", timedelta(minutes=config.JWT_ACCESS_TTL_MINUTES)),
        "refresh_token": _token(user_id, role, "refresh", timedelta(days=config.JWT_REFRESH_TTL_DAYS)),
        "token_type": "bearer",
        "expires_in": config.JWT_ACCESS_TTL_MINUTES * 60,
    }


def decode_token(token: str, expected_type: str) -> dict:
    """Бросает jwt.PyJWTError при неверной подписи/сроке/типе."""
    data = jwt.decode(token, config.JWT_SECRET, algorithms=[config.JWT_ALGORITHM], options={"require": ["exp", "sub"]})
    if data.get("type") != expected_type:
        raise jwt.InvalidTokenError("wrong token type")
    return data
