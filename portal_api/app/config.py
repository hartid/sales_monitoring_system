import os


def _req(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name} is not set (define it in .env)") from None


PG_DSN = _req("PG_DSN")
CH_HOST, CH_PORT = _req("CH_HOST"), int(_req("CH_PORT"))
CH_USER, CH_PASSWORD, CH_DB = _req("CH_USER"), _req("CH_PASSWORD"), _req("CH_DB")

JWT_SECRET, JWT_ALGORITHM = _req("JWT_SECRET"), _req("JWT_ALGORITHM")
JWT_ACCESS_TTL_MINUTES = int(_req("JWT_ACCESS_TTL_MINUTES"))
JWT_REFRESH_TTL_DAYS = int(_req("JWT_REFRESH_TTL_DAYS"))
LOGIN_MAX_ATTEMPTS = int(_req("LOGIN_MAX_ATTEMPTS"))
LOGIN_LOCK_MINUTES = int(_req("LOGIN_LOCK_MINUTES"))

SHOP_ID_START = int(_req("SHOP_ID_START"))
ADMIN_NOTIFY_EMAIL = _req("ADMIN_NOTIFY_EMAIL")
DEFAULT_ADMIN_EMAIL, DEFAULT_ADMIN_PASSWORD = _req("DEFAULT_ADMIN_EMAIL"), _req("DEFAULT_ADMIN_PASSWORD")
DEFAULT_TECH_EMAIL, DEFAULT_TECH_PASSWORD = _req("DEFAULT_TECH_EMAIL"), _req("DEFAULT_TECH_PASSWORD")

SMTP_HOST, SMTP_PORT = _req("SMTP_HOST"), int(_req("SMTP_PORT"))
SMTP_SECURITY = _req("SMTP_SECURITY").lower()
SMTP_USER, SMTP_PASSWORD, SMTP_FROM = _req("SMTP_USER"), _req("SMTP_PASSWORD"), _req("SMTP_FROM")
TIMEZONE = _req("TIMEZONE")

PORTAL_PUBLIC_URL = _req("PORTAL_PUBLIC_URL").rstrip("/")
GRAFANA_PUBLIC_URL = _req("GRAFANA_PUBLIC_URL").rstrip("/")
INGEST_PUBLIC_URL = _req("INGEST_PUBLIC_URL").rstrip("/")
CORS_ORIGINS = [o.strip() for o in _req("PORTAL_CORS_ORIGINS").split(",") if o.strip()]
