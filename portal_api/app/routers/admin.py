from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request

from .. import mailer
from ..db import audit, create_api_key
from ..deps import require_roles
from ..metrics import DECISIONS
from ..schemas import ApproveUserIn, DecisionIn
from .shops import shop_card

router = APIRouter(prefix="/api/admin", tags=["admin"])
ADMIN = Depends(require_roles("admin"))
STATUS_ORDER = "CASE status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END"


def user_card(u: dict) -> dict:
    return {"id": u["user_id"], "email": u["email"], "role": u["role"], "requested_role": u["requested_role"],
            "justification": u["role_justification"], "status": u["status"], "created_at": u["created_at"],
            "decided_at": u["decided_at"], "decision_reason": u["decision_reason"], "last_login_at": u["last_login_at"],
            **({"decided_by": u["decided_by_email"]} if "decided_by_email" in u else {}),
            **({"shops_count": u["shops_count"]} if "shops_count" in u else {})}


def _conn(request: Request):
    return request.app.state.pg.connection()


@router.get("/summary", summary="Счётчики для бейджей вкладок")
def summary(request: Request, admin: dict = ADMIN):
    with _conn(request) as conn:
        u = conn.execute("SELECT status, count(*) AS n FROM portal_users GROUP BY status").fetchall()
        s = conn.execute("SELECT status, count(*) AS n FROM portal_shops GROUP BY status").fetchall()
    return {"users": {r["status"]: r["n"] for r in u}, "shops": {r["status"]: r["n"] for r in s}}


# ------------------------------------------------------------------------ вкладка «Пользователи»
@router.get("/users", summary="Все карточки пользователей: новые заявки сверху, затем действующие")
def list_users(request: Request, admin: dict = ADMIN, status: str | None = Query(default=None, pattern="^(pending|active|rejected|revoked)$"),
               role: str | None = Query(default=None, pattern="^(admin|shop_owner|analyst|tech)$"),
               q: str | None = Query(default=None, max_length=100), limit: int = Query(default=100, ge=1, le=500),
               offset: int = Query(default=0, ge=0)):
    sql, args = [f"SELECT u.*, (SELECT count(*) FROM portal_shops s WHERE s.owner_id = u.user_id) AS shops_count "
                 "FROM portal_users u WHERE true"], []
    if status:
        sql.append("AND u.status = %s"); args.append(status)
    if role:
        sql.append("AND (u.role = %s OR u.requested_role = %s)"); args += [role, role]
    if q:
        sql.append("AND u.email ILIKE %s"); args.append(f"%{q}%")
    sql.append(f"ORDER BY CASE u.status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, u.created_at DESC LIMIT %s OFFSET %s")
    args += [limit, offset]
    with _conn(request) as conn:
        rows = conn.execute(" ".join(sql), args).fetchall()
    return [user_card(r) for r in rows]


def _get_user(conn, user_id: int) -> dict:
    u = conn.execute("SELECT u.*, d.email AS decided_by_email, (SELECT count(*) FROM portal_shops s WHERE s.owner_id = u.user_id) "
                     "AS shops_count FROM portal_users u LEFT JOIN portal_users d ON d.user_id = u.decided_by "
                     "WHERE u.user_id = %s FOR UPDATE OF u", (user_id,)).fetchone()
    if not u:
        raise HTTPException(404, "Пользователь не найден")
    return u


@router.get("/users/{user_id}", summary="Карточка пользователя")
def get_user(user_id: int, request: Request, admin: dict = ADMIN):
    with _conn(request) as conn:
        return user_card(_get_user(conn, user_id))


@router.post("/users/{user_id}/approve", summary="Одобрить заявку (пользователю уйдёт письмо)")
def approve_user(user_id: int, request: Request, background: BackgroundTasks, body: ApproveUserIn | None = None,
                 admin: dict = ADMIN):
    with _conn(request) as conn:
        u = _get_user(conn, user_id)
        if u["status"] not in ("pending", "rejected"):
            raise HTTPException(409, f"Заявку в статусе «{u['status']}» одобрить нельзя")
        role = (body.role if body and body.role else None) or u["requested_role"]
        conn.execute("UPDATE portal_users SET status = 'active', role = %s, decided_at = now(), decided_by = %s, "
                     "decision_reason = NULL WHERE user_id = %s", (role, admin["user_id"], user_id))
        audit(conn, admin["user_id"], "user.approve", f"user:{user_id}", {"role": role})
    DECISIONS.labels("user", "approve").inc()
    background.add_task(mailer.user_approved, u["email"], role)
    return {"id": user_id, "status": "active", "role": role}


@router.post("/users/{user_id}/reject", summary="Отклонить заявку (пользователю уйдёт письмо)")
def reject_user(user_id: int, request: Request, background: BackgroundTasks, body: DecisionIn | None = None,
                admin: dict = ADMIN):
    reason = body.reason if body else None
    with _conn(request) as conn:
        u = _get_user(conn, user_id)
        if u["status"] != "pending":
            raise HTTPException(409, "Отклонить можно только заявку в статусе «pending»")
        conn.execute("UPDATE portal_users SET status = 'rejected', decided_at = now(), decided_by = %s, "
                     "decision_reason = %s WHERE user_id = %s", (admin["user_id"], reason, user_id))
        audit(conn, admin["user_id"], "user.reject", f"user:{user_id}", {"reason": reason})
    DECISIONS.labels("user", "reject").inc()
    background.add_task(mailer.user_rejected, u["email"], reason)
    return {"id": user_id, "status": "rejected"}


@router.post("/users/{user_id}/revoke", summary="Отозвать доступ действующего пользователя")
def revoke_user(user_id: int, request: Request, background: BackgroundTasks, body: DecisionIn | None = None,
                admin: dict = ADMIN):
    reason = body.reason if body else None
    with _conn(request) as conn:
        u = _get_user(conn, user_id)
        if u["user_id"] == admin["user_id"]:
            raise HTTPException(400, "Нельзя отозвать доступ у самого себя")
        if u["role"] == "admin":
            raise HTTPException(403, "Доступ администратора отозвать нельзя")
        if u["status"] != "active":
            raise HTTPException(409, "Отозвать можно только доступ действующего пользователя")
        conn.execute("UPDATE portal_users SET status = 'revoked', decided_at = now(), decided_by = %s, "
                     "decision_reason = %s WHERE user_id = %s", (admin["user_id"], reason, user_id))
        audit(conn, admin["user_id"], "user.revoke", f"user:{user_id}", {"reason": reason})
    DECISIONS.labels("user", "revoke").inc()
    background.add_task(mailer.user_revoked, u["email"], reason)
    return {"id": user_id, "status": "revoked"}


# -------------------------------------------------------------------------- вкладка «Магазины»
def _shop_row(conn, pk: int) -> dict:
    s = conn.execute("SELECT s.*, u.email AS owner_email FROM portal_shops s JOIN portal_users u ON u.user_id = s.owner_id "
                     "WHERE s.portal_shop_id = %s FOR UPDATE OF s", (pk,)).fetchone()
    if not s:
        raise HTTPException(404, "Магазин не найден")
    return s


def admin_shop_card(s: dict) -> dict:
    return {**shop_card(s), "owner_email": s["owner_email"], "owner_id": s["owner_id"]}


@router.get("/shops", summary="Магазины: заявки сверху, затем действующие")
def list_shops(request: Request, admin: dict = ADMIN, status: str | None = Query(default=None, pattern="^(pending|active|rejected|revoked)$"),
               owner_id: int | None = None, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    sql, args = ["SELECT s.*, u.email AS owner_email FROM portal_shops s JOIN portal_users u ON u.user_id = s.owner_id WHERE true"], []
    if status:
        sql.append("AND s.status = %s"); args.append(status)
    if owner_id:
        sql.append("AND s.owner_id = %s"); args.append(owner_id)
    sql.append("ORDER BY CASE s.status WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, s.requested_at DESC LIMIT %s OFFSET %s")
    args += [limit, offset]
    with _conn(request) as conn:
        return [admin_shop_card(r) for r in conn.execute(" ".join(sql), args).fetchall()]


@router.get("/shops/{shop_pk}", summary="Карточка магазина")
def get_shop(shop_pk: int, request: Request, admin: dict = ADMIN):
    with _conn(request) as conn:
        return admin_shop_card(_shop_row(conn, shop_pk))


@router.post("/shops/{shop_pk}/approve", summary="Одобрить магазин: выдаётся shop_id, API_key уходит владельцу на почту")
def approve_shop(shop_pk: int, request: Request, admin: dict = ADMIN):
    with _conn(request) as conn:
        s = _shop_row(conn, shop_pk)
        if s["status"] not in ("pending", "rejected"):
            raise HTTPException(409, f"Заявку в статусе «{s['status']}» одобрить нельзя")
        shop_id = conn.execute("SELECT nextval('portal_shop_id_seq') AS v").fetchone()["v"]
        key, token_id = create_api_key(conn, shop_id)
        conn.execute("UPDATE portal_shops SET status = 'active', shop_id = %s, token_id = %s, decided_at = now(), "
                     "decided_by = %s, decision_reason = NULL WHERE portal_shop_id = %s",
                     (shop_id, token_id, admin["user_id"], shop_pk))
        audit(conn, admin["user_id"], "shop.approve", f"shop:{shop_pk}", {"shop_id": shop_id})
        try:  # письмо до коммита: ключ нигде не хранится, поэтому при сбое почты решение откатывается
            mailer.shop_approved(s["owner_email"], s["name"], shop_id, key)
        except mailer.MailError as e:
            raise HTTPException(502, f"{e}. Одобрение не сохранено, повторите позже.") from None
    DECISIONS.labels("shop", "approve").inc()
    return {"id": shop_pk, "status": "active", "shop_id": shop_id, "message": "API-ключ отправлен владельцу на почту"}


@router.post("/shops/{shop_pk}/reject", summary="Отказать в регистрации магазина (владельцу уйдёт письмо)")
def reject_shop(shop_pk: int, request: Request, background: BackgroundTasks, body: DecisionIn | None = None,
                admin: dict = ADMIN):
    reason = body.reason if body else None
    with _conn(request) as conn:
        s = _shop_row(conn, shop_pk)
        if s["status"] != "pending":
            raise HTTPException(409, "Отклонить можно только заявку в статусе «pending»")
        conn.execute("UPDATE portal_shops SET status = 'rejected', decided_at = now(), decided_by = %s, "
                     "decision_reason = %s WHERE portal_shop_id = %s", (admin["user_id"], reason, shop_pk))
        audit(conn, admin["user_id"], "shop.reject", f"shop:{shop_pk}", {"reason": reason})
    DECISIONS.labels("shop", "reject").inc()
    background.add_task(mailer.shop_rejected, s["owner_email"], s["name"], reason)
    return {"id": shop_pk, "status": "rejected"}


@router.post("/shops/{shop_pk}/revoke", summary="Отозвать доступ действующего магазина (API-ключ перестаёт работать)")
def revoke_shop(shop_pk: int, request: Request, background: BackgroundTasks, body: DecisionIn | None = None,
                admin: dict = ADMIN):
    reason = body.reason if body else None
    with _conn(request) as conn:
        s = _shop_row(conn, shop_pk)
        if s["status"] != "active":
            raise HTTPException(409, "Отозвать можно только действующий магазин")
        conn.execute("UPDATE api_tokens SET revoked = true WHERE shop_id = %s", (s["shop_id"],))
        conn.execute("UPDATE portal_shops SET status = 'revoked', decided_at = now(), decided_by = %s, "
                     "decision_reason = %s WHERE portal_shop_id = %s", (admin["user_id"], reason, shop_pk))
        audit(conn, admin["user_id"], "shop.revoke", f"shop:{shop_pk}", {"reason": reason})
    DECISIONS.labels("shop", "revoke").inc()
    background.add_task(mailer.shop_revoked, s["owner_email"], s["name"], reason)
    return {"id": shop_pk, "status": "revoked"}
