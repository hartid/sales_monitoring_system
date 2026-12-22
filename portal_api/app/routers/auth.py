import logging
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from .. import config, mailer
from ..deps import current_user
from ..metrics import AUTH_EVENTS
from ..schemas import ChangePasswordIn, LoginIn, RefreshIn, RegisterIn
from ..security import create_tokens, decode_token, hash_password, verify_password

log = logging.getLogger("portal.auth")
router = APIRouter(prefix="/api/auth", tags=["auth"])

MENU = {  # вкладки/кнопки интерфейса по ролям (для будущего фронта)
    "admin": ["users", "shops", "dashboards", "tech_dashboards"],
    "analyst": ["dashboards"],
    "shop_owner": ["dashboards", "my_shops", "register_shop"],
    "tech": ["tech_dashboards"],
}


def public_user(u: dict) -> dict:
    return {"id": u["user_id"], "email": u["email"], "role": u["role"], "status": u["status"],
            "menu": MENU.get(u["role"], []), "can_register_shop": u["role"] == "shop_owner"}


@router.post("/register", status_code=202, summary="Заявка на регистрацию (shop_owner / analyst)")
def register(body: RegisterIn, request: Request, background: BackgroundTasks):
    email = body.email.lower()
    with request.app.state.pg.connection() as conn:
        row = conn.execute("SELECT user_id, status FROM portal_users WHERE lower(email) = %s", (email,)).fetchone()
        if row and row["status"] != "rejected":
            raise HTTPException(409, "Пользователь с такой почтой уже существует или заявка уже подана")
        if row:  # повторная подача после отказа
            user = conn.execute(
                "UPDATE portal_users SET password_hash = %s, requested_role = %s, role_justification = %s, "
                "status = 'pending', created_at = now(), decided_at = NULL, decided_by = NULL, decision_reason = NULL "
                "WHERE user_id = %s RETURNING *",
                (hash_password(body.password), body.role, body.justification, row["user_id"])).fetchone()
        else:
            user = conn.execute(
                "INSERT INTO portal_users (email, password_hash, requested_role, role_justification, status) "
                "VALUES (%s, %s, %s, %s, 'pending') RETURNING *",
                (email, hash_password(body.password), body.role, body.justification)).fetchone()
    AUTH_EVENTS.labels("registered").inc()
    background.add_task(mailer.notify_admin_new_user, user)  # заявка «улетает» администратору
    return {"status": "pending", "message": "Заявка отправлена администратору. О решении сообщим на почту."}


@router.post("/login", summary="Вход по почте и паролю, возвращает JWT")
def login(body: LoginIn, request: Request):
    email = body.email.strip().lower()
    now = datetime.now(timezone.utc)
    error: tuple[int, str] | None = None          # исключение выбрасывается ПОСЛЕ коммита: иначе счётчик попыток откатится
    with request.app.state.pg.connection() as conn:
        user = conn.execute("SELECT * FROM portal_users WHERE lower(email) = %s", (email,)).fetchone()
        if user and user["locked_until"] and user["locked_until"] > now:
            AUTH_EVENTS.labels("login_locked").inc()
            error = (429, f"Слишком много неудачных попыток. Повторите после "
                          f"{user['locked_until'].astimezone(mailer.TZ).strftime('%H:%M')}")
        elif not verify_password(body.password, user["password_hash"] if user else None):
            if user:
                attempts = user["failed_logins"] + 1
                lock = now + timedelta(minutes=config.LOGIN_LOCK_MINUTES) if attempts >= config.LOGIN_MAX_ATTEMPTS else None
                conn.execute("UPDATE portal_users SET failed_logins = %s, locked_until = %s WHERE user_id = %s",
                             (0 if lock else attempts, lock, user["user_id"]))
            AUTH_EVENTS.labels("login_failed").inc()
            error = (401, "Неверная почта или пароль")
        elif user["status"] != "active":  # пароль верный, но доступа нет
            AUTH_EVENTS.labels("login_not_active").inc()
            error = (403, {"pending": "Заявка на регистрацию ещё рассматривается администратором",
                           "rejected": "В регистрации отказано",
                           "revoked": "Доступ отозван администратором"}[user["status"]])
        else:
            conn.execute("UPDATE portal_users SET failed_logins = 0, locked_until = NULL, last_login_at = now() "
                         "WHERE user_id = %s", (user["user_id"],))
    if error:
        raise HTTPException(*error)
    AUTH_EVENTS.labels("login_ok").inc()
    return {**create_tokens(user["user_id"], user["role"]), "user": public_user(user)}


@router.post("/refresh", summary="Обновить access-токен по refresh-токену")
def refresh(body: RefreshIn, request: Request):
    try:
        data = decode_token(body.refresh_token, "refresh")
        user_id = int(data["sub"])
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "Недействительный refresh-токен") from None
    with request.app.state.pg.connection() as conn:
        user = conn.execute("SELECT * FROM portal_users WHERE user_id = %s", (user_id,)).fetchone()
    if not user or user["status"] != "active":
        raise HTTPException(401, "Доступ отозван")
    AUTH_EVENTS.labels("refreshed").inc()
    return {**create_tokens(user["user_id"], user["role"]), "user": public_user(user)}


@router.get("/me", summary="Текущий пользователь, его роль и доступные вкладки")
def me(user: dict = Depends(current_user)):
    return public_user(user)


@router.post("/change-password", summary="Смена пароля (в т.ч. дефолтного admin/tech)")
def change_password(body: ChangePasswordIn, request: Request, user: dict = Depends(current_user)):
    if not verify_password(body.old_password, user["password_hash"]):
        raise HTTPException(400, "Старый пароль указан неверно")
    with request.app.state.pg.connection() as conn:
        conn.execute("UPDATE portal_users SET password_hash = %s WHERE user_id = %s",
                     (hash_password(body.new_password), user["user_id"]))
    AUTH_EVENTS.labels("password_changed").inc()
    return {"message": "Пароль изменён"}
