from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter("portal_http_requests_total", "HTTP-запросы portal-api", ["method", "path", "status"])
HTTP_DURATION = Histogram("portal_http_request_duration_seconds", "Время обработки запроса", ["method", "path"],
                          buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10))
HTTP_INFLIGHT = Gauge("portal_http_requests_in_progress", "Запросов в обработке")
AUTH_EVENTS = Counter("portal_auth_events_total", "События авторизации", ["event"])
EMAILS = Counter("portal_emails_total", "Письма пользователям", ["result", "kind"])
DECISIONS = Counter("portal_admin_decisions_total", "Решения администратора", ["entity", "decision"])


def init_metrics() -> None:
    """Нулевая инициализация: панели показывают 0, а не No data."""
    for e in ("login_ok", "login_failed", "login_locked", "login_not_active", "registered", "refreshed", "password_changed"):
        AUTH_EVENTS.labels(e).inc(0)
    for r in ("sent", "failed"):
        EMAILS.labels(r, "any").inc(0)
    for ent in ("user", "shop"):
        for d in ("approve", "reject", "revoke"):
            DECISIONS.labels(ent, d).inc(0)
