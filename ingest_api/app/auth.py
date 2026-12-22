import hashlib
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request

from .metrics import AUTH_FAILURES


@dataclass
class Principal:
    shop_id: int
    scopes: set[str]


def authenticate(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> Principal:
    """API-токен: `Authorization: Bearer <token>` или `X-API-Key: <token>`."""
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    token = token or x_api_key
    if not token:
        AUTH_FAILURES.labels("missing_token").inc()
        raise HTTPException(401, "missing API token")
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with request.app.state.pg.connection() as conn:
        row = conn.execute(
            "SELECT shop_id, scopes FROM api_tokens "
            "WHERE token_hash = %s AND NOT revoked AND (expires_at IS NULL OR expires_at > now())",
            (token_hash,),
        ).fetchone()
    if not row:
        AUTH_FAILURES.labels("invalid_token").inc()
        raise HTTPException(401, "invalid or expired API token")
    return Principal(shop_id=row[0], scopes=set(row[1]))


def require_scope(scope: str):
    def dep(principal: Principal = Depends(authenticate)) -> Principal:
        if scope not in principal.scopes:
            AUTH_FAILURES.labels("missing_scope").inc()
            raise HTTPException(403, f"token has no scope {scope}")
        return principal
    return dep
