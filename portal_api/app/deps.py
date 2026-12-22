import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .security import decode_token

bearer = HTTPBearer(auto_error=False, description="JWT access token (POST /api/auth/login)")


def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    """Пользователь по JWT. Статус и роль читаются из БД на каждый запрос: отзыв доступа действует сразу."""
    if creds is None:
        raise HTTPException(401, "Требуется авторизация", headers={"WWW-Authenticate": "Bearer"})
    try:
        data = decode_token(creds.credentials, "access")
        user_id = int(data["sub"])
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "Недействительный или просроченный токен", headers={"WWW-Authenticate": "Bearer"}) from None
    with request.app.state.pg.connection() as conn:
        user = conn.execute("SELECT * FROM portal_users WHERE user_id = %s", (user_id,)).fetchone()
    if not user or user["status"] != "active":
        raise HTTPException(401, "Доступ отозван или пользователь не найден", headers={"WWW-Authenticate": "Bearer"})
    return user


def require_roles(*roles: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in roles:
            raise HTTPException(403, "Недостаточно прав для этого действия")
        return user
    return dep
