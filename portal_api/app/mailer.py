"""Письма portal-api: уведомления администратору и пользователям. SMTP - из .env."""
from __future__ import annotations

import html
import logging
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from zoneinfo import ZoneInfo

from . import config
from .metrics import EMAILS

log = logging.getLogger("portal.mail")
PREFIX = "Sales Monitoring"
TZ = ZoneInfo(config.TIMEZONE)


class MailError(RuntimeError):
    pass


def now_local() -> str:
    return datetime.now(TZ).strftime("%d.%m.%Y %H:%M")


def _send(msg: EmailMessage) -> None:
    ctx = ssl.create_default_context()
    smtp = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=15, context=ctx) if config.SMTP_SECURITY == "ssl" \
        else smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15)
    with smtp:
        if config.SMTP_SECURITY == "starttls":
            smtp.starttls(context=ctx)
        if config.SMTP_USER:
            smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
        smtp.send_message(msg)


def send_mail(to: str, subject: str, lines: list[str], kind: str, strict: bool = False) -> bool:
    """Отправка письма. strict=True - ошибка пробрасывается (для писем с API-ключом);
    иначе сбой логируется и считается в метрике portal_emails_total{result="failed"}."""
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = f"{PREFIX}: {subject}", config.SMTP_FROM, to
    msg["Date"], msg["Message-ID"] = formatdate(localtime=True), make_msgid()
    msg.set_content("\n".join(lines))
    paragraphs = "".join(f"<p style='margin:6px 0'>{html.escape(x) if x else '&nbsp;'}</p>" for x in lines)
    msg.add_alternative(f"<html><body style='font-family:Arial,sans-serif;max-width:640px'>{paragraphs}</body></html>",
                        subtype="html")
    try:
        _send(msg)
    except Exception as e:  # noqa: BLE001
        EMAILS.labels("failed", kind).inc()
        log.exception("email '%s' to %s failed", kind, to)
        if strict:
            raise MailError(f"Не удалось отправить письмо ({e.__class__.__name__}). Проверьте SMTP в .env") from e
        return False
    EMAILS.labels("sent", kind).inc()
    return True


# ------------------------------------------------------------------- администратору
def notify_admin_new_user(user: dict) -> None:
    send_mail(config.ADMIN_NOTIFY_EMAIL, "новая заявка на регистрацию", [
        "Новая заявка на регистрацию пользователя.", "",
        f"Почта: {user['email']}", f"Желаемая роль: {user['requested_role']}",
        f"Обоснование: {user['role_justification']}", f"Время: {now_local()}", "",
        "Рассмотрите заявку во вкладке «Пользователи»."], "admin_new_user")


def notify_admin_new_shop(owner_email: str, shop: dict) -> None:
    send_mail(config.ADMIN_NOTIFY_EMAIL, "новая заявка на регистрацию магазина", [
        "Новая заявка на регистрацию магазина.", "",
        f"Владелец: {owner_email}", f"Название: {shop['name']}", f"Описание: {shop['description'] or '-'}",
        f"Время: {now_local()}", "", "Рассмотрите заявку во вкладке «Магазины»."], "admin_new_shop")


# ------------------------------------------------------------------ пользователям
def user_approved(email: str, role: str) -> None:
    send_mail(email, "заявка одобрена", [
        "Ваша заявка на регистрацию одобрена.", f"Роль: {role}", "",
        "Теперь вы можете войти в сервис под своей почтой и паролем."], "user_approved")


def user_rejected(email: str, reason: str | None) -> None:
    send_mail(email, "в регистрации отказано", [
        "К сожалению, ваша заявка на регистрацию отклонена.", f"Причина: {reason}" if reason else ""], "user_rejected")


def user_revoked(email: str, reason: str | None) -> None:
    send_mail(email, "доступ отозван", [
        "Ваш доступ к сервису отозван администратором.", f"Причина: {reason}" if reason else ""], "user_revoked")


def shop_key_lines(shop_name: str, shop_id: int, api_key: str) -> list[str]:
    from . import config as c
    return [f"Магазин «{shop_name}» зарегистрирован.", "",
            f"shop_id: {shop_id}", f"API_key: {api_key}", "",
            "Ключ показывается только в этом письме, сохраните его в безопасном месте.",
            f"Отправляйте данные: POST {c.INGEST_PUBLIC_URL}/api/v1/ingest/{{shops|clients|sellers|products|orders}}",
            "Заголовок: Authorization: Bearer <API_key>  (или X-API-Key: <API_key>)"]


def shop_approved(email: str, shop_name: str, shop_id: int, api_key: str) -> None:
    send_mail(email, "магазин зарегистрирован, API-ключ", shop_key_lines(shop_name, shop_id, api_key),
              "shop_approved", strict=True)


def shop_key_rotated(email: str, shop_name: str, shop_id: int, api_key: str) -> None:
    send_mail(email, "новый API-ключ магазина", ["Ключ перевыпущен, прежний больше не действует.", ""]
              + shop_key_lines(shop_name, shop_id, api_key), "shop_key_rotated", strict=True)


def shop_rejected(email: str, shop_name: str, reason: str | None) -> None:
    send_mail(email, "в регистрации магазина отказано", [
        f"Заявка на регистрацию магазина «{shop_name}» отклонена.", f"Причина: {reason}" if reason else ""], "shop_rejected")


def shop_revoked(email: str, shop_name: str, reason: str | None) -> None:
    send_mail(email, "доступ магазина отозван", [
        f"Доступ магазина «{shop_name}» отозван: API-ключ больше не действует.",
        f"Причина: {reason}" if reason else ""], "shop_revoked")
