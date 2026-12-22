from fastapi import APIRouter, Depends, HTTPException, Query

from .. import config
from ..deps import current_user

router = APIRouter(prefix="/api/dashboards", tags=["dashboards"])

# Бизнес-дашборды (данные витрин ClickHouse) и технические (Prometheus).
CATALOG = [
    {"key": "sales-overview", "title": "Sales Overview", "kind": "business", "grafana_uid": "sales-overview",
     "description": "Выручка, себестоимость, комиссия, прибыль, заказы, средний чек, топы, категории, бренды, магазины, сегменты",
     "data_api": ["/api/analytics/overview", "/api/analytics/top-products", "/api/analytics/categories",
                  "/api/analytics/brands", "/api/analytics/shops", "/api/analytics/segments"]},
    {"key": "sellers", "title": "Sellers", "kind": "business", "grafana_uid": "sales-sellers",
     "description": "Рейтинг продавцов, вклад в выручку, выручка по регионам", "data_api": ["/api/analytics/sellers"]},
    {"key": "system-health", "title": "System Health (технический)", "kind": "tech", "grafana_uid": "tech-system-health",
     "description": "Состояние сервисов, нагрузка, Kafka, ClickHouse, Airflow, алерты", "data_api": []},
]
# kind -> роли, которым он доступен
VISIBLE = {"business": {"admin", "analyst", "shop_owner"}, "tech": {"admin", "tech"}}
# Прямая ссылка на Grafana (видит все магазины): только роли с доступом ко всем данным вида.
GRAFANA_ROLES = {"business": {"admin", "analyst"}, "tech": {"admin", "tech"}}


def describe(d: dict, role: str) -> dict:
    item = {"key": d["key"], "title": d["title"], "kind": d["kind"], "description": d["description"],
            "scope": "own_shops" if (d["kind"] == "business" and role == "shop_owner") else "all"}
    if role in GRAFANA_ROLES[d["kind"]]:
        item["grafana_url"] = f"/api/dashboards/{d['key']}/snapshot"
    if d["data_api"]:  # для shop_owner данные отдаёт только API: фильтр по его магазинам выполняется на сервере
        item["data_api"] = d["data_api"]
    return item


@router.get("", summary="Дашборды, доступные текущей роли (вкладки «все дашборды» / «тех дашборды»)")
def list_dashboards(kind: str | None = Query(default=None, pattern="^(business|tech)$"), user: dict = Depends(current_user)):
    return [describe(d, user["role"]) for d in CATALOG
            if user["role"] in VISIBLE[d["kind"]] and (kind is None or d["kind"] == kind)]


@router.get("/{key}", summary="Один дашборд")
def get_dashboard(key: str, user: dict = Depends(current_user)):
    for d in CATALOG:
        if d["key"] == key:
            if user["role"] not in VISIBLE[d["kind"]]:
                raise HTTPException(403, "Нет доступа к этому дашборду")
            return describe(d, user["role"])
    raise HTTPException(404, "Дашборд не найден")

@router.get("/{key}/snapshot")
def dashboard_snapshot(key: str, user: dict = Depends(current_user)):
    from .render import snapshot

    board = next((d for d in CATALOG if d["key"] == key), None)
    if not board:
        raise HTTPException(404, "Дашборд не найден")
    if user["role"] not in GRAFANA_ROLES[board["kind"]]:
        raise HTTPException(403, "Нет доступа к снимку")
    return snapshot(board["grafana_uid"])
