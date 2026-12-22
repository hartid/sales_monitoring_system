from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from .. import mailer
from ..db import audit, create_api_key
from ..deps import require_roles
from ..schemas import ShopIn

router = APIRouter(prefix="/api/shops", tags=["shops (shop_owner)"])
OWNER = Depends(require_roles("shop_owner"))


def shop_card(s: dict) -> dict:
    return {"id": s["portal_shop_id"], "name": s["name"], "description": s["description"], "status": s["status"],
            "shop_id": s["shop_id"], "requested_at": s["requested_at"], "decided_at": s["decided_at"],
            "decision_reason": s["decision_reason"]}


@router.post("", status_code=201, summary="Зарегистрировать магазин (заявка администратору)")
def register_shop(body: ShopIn, request: Request, background: BackgroundTasks, user: dict = OWNER):
    with request.app.state.pg.connection() as conn:
        names = conn.execute("SELECT name FROM portal_shops WHERE owner_id = %s AND status IN ('pending', 'active')",
                             (user["user_id"],)).fetchall()
        if body.name.strip().casefold() in {r["name"].casefold() for r in names}:  # регистр сравниваем в Python: не зависит от локали БД
            raise HTTPException(409, "У вас уже есть магазин с таким названием")
        shop = conn.execute(
            "INSERT INTO portal_shops (owner_id, name, description, status) VALUES (%s, %s, %s, 'pending') RETURNING *",
            (user["user_id"], body.name.strip(), body.description)).fetchone()
        audit(conn, user["user_id"], "shop.request", f"shop:{shop['portal_shop_id']}", {"name": body.name})
    background.add_task(mailer.notify_admin_new_shop, user["email"], shop)
    return shop_card(shop)


@router.get("", summary="Мои магазины")
def my_shops(request: Request, user: dict = OWNER):
    with request.app.state.pg.connection() as conn:
        rows = conn.execute("SELECT * FROM portal_shops WHERE owner_id = %s ORDER BY requested_at DESC",
                            (user["user_id"],)).fetchall()
    return [shop_card(r) for r in rows]


@router.get("/{shop_pk}", summary="Карточка моего магазина")
def my_shop(shop_pk: int, request: Request, user: dict = OWNER):
    with request.app.state.pg.connection() as conn:
        row = conn.execute("SELECT * FROM portal_shops WHERE portal_shop_id = %s AND owner_id = %s",
                           (shop_pk, user["user_id"])).fetchone()
    if not row:
        raise HTTPException(404, "Магазин не найден")
    return shop_card(row)


@router.post("/{shop_pk}/rotate-key", summary="Перевыпустить API-ключ (новый придёт на почту)")
def rotate_key(shop_pk: int, request: Request, user: dict = OWNER):
    with request.app.state.pg.connection() as conn:
        shop = conn.execute("SELECT * FROM portal_shops WHERE portal_shop_id = %s AND owner_id = %s FOR UPDATE",
                            (shop_pk, user["user_id"])).fetchone()
        if not shop:
            raise HTTPException(404, "Магазин не найден")
        if shop["status"] != "active":
            raise HTTPException(409, "Ключ можно перевыпустить только для действующего магазина")
        conn.execute("UPDATE api_tokens SET revoked = true WHERE token_id = %s", (shop["token_id"],))
        key, token_id = create_api_key(conn, shop["shop_id"])
        conn.execute("UPDATE portal_shops SET token_id = %s WHERE portal_shop_id = %s", (token_id, shop_pk))
        audit(conn, user["user_id"], "shop.rotate_key", f"shop:{shop_pk}")
        try:  # письмо до коммита: если не ушло - откат, прежний ключ остаётся рабочим
            mailer.shop_key_rotated(user["email"], shop["name"], shop["shop_id"], key)
        except mailer.MailError as e:
            raise HTTPException(502, str(e)) from None
    return {"message": "Новый API-ключ отправлен на вашу почту"}
