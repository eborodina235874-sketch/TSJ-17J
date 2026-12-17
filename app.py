#!/usr/bin/env python3
"""Мини-сервис заявок для ТСЖ.

Запуск:
    python app.py

Сервис использует только стандартную библиотеку Python и SQLite.
Внешние пакеты устанавливать не нужно.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import smtplib
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import traceback
import webbrowser
import zipfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

from classifier import (
    CATEGORY_OTHER,
    DEMO_SCENARIOS,
    ClassifierError,
    build_classifier,
    load_env_file,
    parse_classification,
)
import pages

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_DB_PATH = BASE_DIR / "data" / "requests.db"
DEFAULT_DEMO_DB_PATH = BASE_DIR / "data" / "demo.db"
RECEIPTS_DIR = BASE_DIR / "data" / "receipts"
PAYMENTS_START_PERIOD = "2026-01"
MAX_RECEIPT_FILE_BYTES = 50 * 1024 * 1024
RECEIPT_FILENAME_PATTERN = re.compile(
    r"^\s*(\d{1,2})\.(\d{2}|\d{4})\s*[-–—]\s*(\d{1,4}[а-яёa-z]?)",
    re.IGNORECASE,
)
METER_TEMPLATE_PATH = BASE_DIR / "data" / "readings-template.xlsx"
# Соответствие «квартира — лицевой счёт». Файл лежит в папке проекта
# и не публикуется: он нужен для проверки регистраций и определения
# квартиры зарегистрированного жителя.
ACCOUNT_MAP_PATH = BASE_DIR / "кв-л.сч.xlsx"

SPECIALISTS = (
    "слесарь",
    "электрик",
    "бухгалтер",
    "паспортист",
    "председатель ТСЖ",
)
SPECIALIST_BY_CASEFOLD = {item.casefold(): item for item in SPECIALISTS}
RECEIVED_STATUS = "Принята"
MAX_SPECIALIST_LENGTH = 20
MAX_PURPOSE_LENGTH = 80
MAX_BODY_BYTES = 32 * 1024
DAILY_CLASSIFICATION_LIMIT = 5

# Учётные записи, сессии и личный кабинет.
SESSION_COOKIE = "tsj_session"
SESSION_TTL_DAYS = 30
PBKDF2_ITERATIONS = 120_000
ADMIN_LOGIN = "admin"
ADMIN_PASSWORD_ENV = "TSZH_ADMIN_PASSWORD"
MAX_LOGIN_LENGTH = 120
MAX_PASSWORD_LENGTH = 128
MIN_PASSWORD_LENGTH = 6
MAX_MESSAGE_LENGTH = 1000
MAX_ANNOUNCEMENT_TITLE = 120
MAX_ANNOUNCEMENT_BODY = 2000
MAX_TTL_HOURS = 8760
MAX_TTL_DAYS = 365
MAX_CONTACT_ROLE = 120
MAX_CONTACT_NAME = 160
MAX_CONTACT_PHONES = 10
DEFAULT_CONTACTS = (
    ("Председатель ТСЖ", "Иванов Иван Иванович", ("8-900-000-00-01",), True),
    ("Аварийно-диспетчерская служба", "электрик, сантехник", ("8-900-000-00-02", "8-900-000-00-03"), False),
    ("Сантехник", "Пётр", ("8-900-000-00-04",), True),
    ("Лифтёры", "", ("8-900-000-00-05", "8-900-000-00-06"), False),
    ("Горгаз", "аварийная служба, сервис-центр", ("8-900-000-00-07", "8-900-000-00-08"), False),
    ("Паспортный стол, ул. Примерная, 1", "Анна", ("8-900-000-00-09",), False),
    ("Отдел полиции", "участковый", ("8-900-000-00-10",), False),
    ("Ремонт антенн", "", ("8-900-000-00-11",), False),
    ("Ремонт домофона", "", ("8-900-000-00-12",), False),
    ("Поверка счётчиков воды", "", ("8-900-000-00-13",), False),
    ("Шлагбаум №1", "1-й подъезд", ("8-900-000-00-14",), False),
    ("Шлагбаум №2", "соседний двор", ("8-900-000-00-15",), False),
)
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_DIGITS_PATTERN = re.compile(r"^[\d\s()+\-]+$")
ACCOUNT_PATTERN = re.compile(r"^[0-9]{10}$")

# Показания счётчиков. Значения хранятся числом, а типы счётчиков заданы
# здесь, чтобы форма и сервер проверяли один и тот же список.
METER_TYPES = {
    "cold_water": "Холодная вода",
    "hot_water": "Горячая вода",
    "electricity": "Электричество",
}
METER_SUBMISSION_FIELDS = {
    "electricity": "Электроэнергия",
    "cold_water": "Холодная вода",
    "hot_water": "Горячая вода",
    "gas": "Газ",
}
APARTMENT_PATTERN = re.compile(r"^\d{1,4}(?:[а-яёa-z]|\.\d)?$")
ACCOUNT_MAP_PATTERN = re.compile(r"^\d{10}$")
METER_VALUE_PATTERN = re.compile(r"^\d{1,6}(?:[.,]\d{1,3})?$")
MAX_METER_VALUE = 999999.999
MONTHS_NOMINATIVE = (
    "январь",
    "февраль",
    "март",
    "апрель",
    "май",
    "июнь",
    "июль",
    "август",
    "сентябрь",
    "октябрь",
    "ноябрь",
    "декабрь",
)
CLASSIFICATION_REASON_TEXT = {
    "not_configured": "Ключ DeepSeek API не настроен.",
    "limit_reached": "Достигнут дневной лимит: 5 попыток классификации.",
    "empty_response": "Модель вернула пустой ответ.",
    "invalid_json": "Модель вернула ответ не в формате JSON.",
    "unknown_category": "Модель выбрала неизвестную категорию.",
    "invalid_category": "В ответе модели нет корректной категории.",
    "invalid_summary": "В ответе модели нет корректного описания.",
    "empty_summary": "Модель вернула пустое описание заявки.",
    "summary_too_long": "Описание заявки получилось слишком длинным.",
    "invalid_manual_review": "В ответе модели нет признака ручной проверки.",
    "response_too_long": "Ответ модели превысил допустимую длину.",
    "response_truncated": "Ответ модели оказался обрезан.",
    "api_timeout": "Модель не ответила вовремя.",
    "api_network_error": "Не удалось связаться с DeepSeek API.",
    "api_invalid_response": "DeepSeek API вернул некорректный ответ.",
    "api_response_too_large": "Ответ DeepSeek API оказался слишком большим.",
    "interrupted": "Предыдущая обработка была прервана.",
    "internal_error": "Внутренняя ошибка классификации.",
}
REQUEST_COLUMNS = (
    "number",
    "apartment",
    "specialist",
    "purpose",
    "status",
    "created_at",
    "category",
    "summary",
    "requires_manual_review",
    "classification_status",
    "classification_error",
    "classified_at",
)
REQUEST_SELECT = ", ".join(REQUEST_COLUMNS)

STATIC_ROUTES = {
    "/": STATIC_DIR / "index.html",
    "/static/styles.css": STATIC_DIR / "styles.css",
    "/static/app.js": STATIC_DIR / "app.js",
    "/static/auth.js": STATIC_DIR / "auth.js",
    "/static/cabinet.js": STATIC_DIR / "cabinet.js",
    "/static/admin-download.js": STATIC_DIR / "admin-download.js",
    "/static/admin-contacts.js": STATIC_DIR / "admin-contacts.js",
    "/static/admin-users.js": STATIC_DIR / "admin-users.js",
    "/static/receipt-viewer.js": STATIC_DIR / "receipt-viewer.js",
    "/static/pdf.min.js": STATIC_DIR / "pdf.min.js",
    "/static/pdf.worker.min.js": STATIC_DIR / "pdf.worker.min.js",
    "/static/favicon.svg": STATIC_DIR / "favicon.svg",
    "/static/favicon.ico": STATIC_DIR / "favicon.ico",
    "/static/icon.svg": STATIC_DIR / "icon.svg",
    "/static/icons/icon-192.png": STATIC_DIR / "icons" / "icon-192.png",
    "/static/icons/icon-512.png": STATIC_DIR / "icons" / "icon-512.png",
    "/static/icons/apple-touch-icon.png": STATIC_DIR / "icons" / "apple-touch-icon.png",
}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
PORT_FALLBACK_ATTEMPTS = 10


def validate_static_files() -> None:
    """Проверить, что все файлы интерфейса лежат на своих местах."""
    missing = [
        str(path.relative_to(BASE_DIR))
        for path in STATIC_ROUTES.values()
        if not path.is_file()
    ]
    if missing:
        raise RuntimeError(
            "Не найдены файлы интерфейса: "
            + ", ".join(missing)
            + ". Распакуйте проект полностью и запустите start.bat из его папки."
        )


def _xlsx_text(value: object) -> str:
    """Убрать пробелы вокруг значения ячейки xlsx."""
    return str(value or "").strip()


def _xlsx_column_of(cell: object) -> str:
    """Буква колонки ячейки xlsx: «A», «B»… из адреса вроде «B12»."""
    reference = str(getattr(cell, "attrib", {}).get("r", "") or "")
    match = re.match(r"^([A-Z]+)", reference)
    return match.group(1) if match else ""


def _xlsx_cell_value(cell: object, shared: list[str]) -> str:
    """Значение ячейки xlsx: число, своя или общая строка."""
    attrib = getattr(cell, "attrib", {}) or {}
    raw_value = cell.findtext("{*}v") or ""  # type: ignore[attr-defined]
    raw_value = _xlsx_text(raw_value)
    if attrib.get("t") == "s" and raw_value:
        try:
            index = int(raw_value)
        except ValueError:
            return ""
        if 0 <= index < len(shared):
            return shared[index]
        return ""
    if attrib.get("t") == "inlineStr":
        return _xlsx_text(cell.findtext(".//{*}t"))  # type: ignore[attr-defined]
    return raw_value


def read_account_map(path: Path) -> list[dict[str, str]]:
    """Прочитать таблицу «квартира — лицевой счёт» из xlsx.

    Колонки: «№ кв.» и «лиц.счет». Таблица не публикуется: она нужна
    приложению, чтобы определить квартиру жителя и отклонить
    регистрацию с неизвестным лицевым счётом.
    """
    if not path.is_file():
        return []
    with zipfile.ZipFile(path) as archive:
        shared: list[str] = []
        names = set(archive.namelist())
        if "xl/sharedStrings.xml" in names:
            shared_root = ElementTree.fromstring(
                archive.read("xl/sharedStrings.xml")
            )
            shared = [
                _xlsx_text(si.findtext("{*}t"))
                for si in shared_root.findall("{*}si")
            ]
        sheet_root = ElementTree.fromstring(
            archive.read("xl/worksheets/sheet1.xml")
        )

    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in sheet_root.findall(".//{*}row"):
        cells = {
            _xlsx_column_of(cell): _xlsx_cell_value(cell, shared)
            for cell in row.findall("{*}c")
        }
        apartment = normalize_apartment(cells.get("A"))
        account = re.sub(r"\s+", "", cells.get("B", ""))
        if not apartment or not ACCOUNT_MAP_PATTERN.match(account):
            continue
        if apartment in seen:
            continue
        seen.add(apartment)
        entries.append({"apartment": apartment, "account": account})
    return entries


def account_map_path() -> Path:
    """Путь к таблице соответствий: переопределяется в тестах."""
    return Path(os.environ.get("TSZH_ACCOUNT_MAP", str(ACCOUNT_MAP_PATH)))


def sync_account_map(db_path: str | Path, path: Path | None = None) -> int:
    """Загрузить таблицу соответствий в SQLite; вернуть число строк."""
    entries = read_account_map(path or account_map_path())
    connection = open_db(db_path)
    try:
        connection.execute("DELETE FROM account_map")
        connection.executemany(
            "INSERT INTO account_map (apartment, account) VALUES (?, ?)",
            [(e["apartment"], e["account"]) for e in entries],
        )
        connection.commit()
    finally:
        connection.close()
    return len(entries)


def account_apartment(db_path: str | Path, account: str) -> str | None:
    """Квартира по лицевому счёту или None, если счёт неизвестен."""
    connection = open_db(db_path)
    try:
        row = connection.execute(
            "SELECT apartment FROM account_map WHERE account = ?", (account,)
        ).fetchone()
    finally:
        connection.close()
    return str(row["apartment"]) if row is not None else None


def utc_now_iso() -> str:
    """Вернуть текущий момент в UTC в формате ISO 8601."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def hash_password(password: str) -> str:
    """Сохранить пароль в виде PBKDF2-хеша с отдельной солью."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return (
        f"pbkdf2_sha256${PBKDF2_ITERATIONS}$"
        f"{salt.hex()}${digest.hex()}"
    )


def verify_password(password: str, stored: str) -> bool:
    """Проверить пароль, не раскрывая, что именно не совпало."""
    try:
        algorithm, iterations, salt_hex, digest_hex = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt_hex),
            int(iterations),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def login_key(value: object) -> str:
    """Ключ для поиска: номер лицевого счёта без пробелов."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\s+", "", value.strip())
    if text.casefold() == ADMIN_LOGIN:
        return ADMIN_LOGIN
    return text


def validate_login(value: object) -> tuple[str, str, str | None]:
    """Проверить номер лицевого счёта. Вернуть (как ввели, ключ, ошибка)."""
    if not isinstance(value, str):
        return "", "", "Укажите номер лицевого счёта."
    raw = re.sub(r"\s+", "", value.strip())
    if not raw:
        return "", "", "Укажите номер лицевого счёта."
    if raw.casefold() == ADMIN_LOGIN:
        return raw, ADMIN_LOGIN, None
    if not ACCOUNT_PATTERN.match(raw):
        return raw, "", "Лицевой счёт состоит из 10 цифр."
    return raw, raw, None


def normalize_phone(value: object) -> str:
    """Телефон в виде 7XXXXXXXXXX; пустая строка, если номер некорректный."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or not PHONE_DIGITS_PATTERN.match(text):
        return ""
    digits = re.sub(r"\D", "", text)
    if len(digits) == 10:
        return "7" + digits
    if len(digits) == 11 and digits.startswith("8"):
        return "7" + digits[1:]
    if len(digits) == 11 and digits.startswith("7"):
        return digits
    return ""


def validate_phone(value: object) -> tuple[str, str | None]:
    raw = value.strip() if isinstance(value, str) else ""
    if not raw:
        return "", "Укажите телефон."
    normalized = normalize_phone(raw)
    if not normalized:
        return raw, (
            "Телефон должен содержать 10 или 11 цифр. "
            "Например: 8-900-000-00-16."
        )
    return normalized, None


def normalize_contact_phone(value: object) -> tuple[str, str]:
    """Вернуть подпись и ссылку tel: для телефона контакта."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or not PHONE_DIGITS_PATTERN.match(text):
        return text, ""
    digits = re.sub(r"\D", "", text)
    if not digits:
        return text, ""
    if digits == "02":
        return text, "102"
    if len(digits) == 6:
        return text, "+73812" + digits
    if len(digits) == 10:
        return text, "+7" + digits
    if len(digits) == 11 and digits.startswith("8"):
        return text, "+7" + digits[1:]
    if len(digits) == 11 and digits.startswith("7"):
        return text, "+" + digits
    return text, ""


def validate_email(value: object) -> tuple[str, str | None]:
    if not isinstance(value, str):
        return "", "Укажите почту для квитанций."
    email = value.strip()
    if not email:
        return "", "Укажите почту для квитанций."
    if len(email) > MAX_LOGIN_LENGTH or not EMAIL_PATTERN.match(email):
        return email, "Проверьте адрес почты, например mail@example.ru."
    return email, None


def validate_registration(
    payload: object,
) -> tuple[dict[str, object], dict[str, str]]:
    data = payload if isinstance(payload, dict) else {}
    errors: dict[str, str] = {}

    login, key, login_error = validate_login(data.get("login"))
    if login_error:
        errors["login"] = login_error

    phone, phone_error = validate_phone(data.get("phone"))
    if phone_error:
        errors["phone"] = phone_error

    consent = str(data.get("receipts_consent") or "").casefold() in {
        "1",
        "on",
        "yes",
        "true",
    }
    receipts_email = ""
    if consent:
        receipts_email, email_error = validate_email(data.get("receipts_email"))
        if email_error:
            errors["receipts_email"] = email_error

    return {
        "login": login,
        "login_key": key,
        "password": phone,
        "phone": phone,
        "receipts_consent": consent,
        "receipts_email": receipts_email,
    }, errors


def create_user(db_path: str | Path, cleaned: dict[str, object]) -> dict[str, object]:
    apartment = account_apartment(db_path, str(cleaned["login_key"]))
    connection = open_db(db_path)
    try:
        cursor = connection.execute(
            """
            INSERT INTO users
                (login, login_key, password_hash, apartment, phone,
                 receipts_email, receipts_consent, is_admin, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                cleaned["login"],
                cleaned["login_key"],
                hash_password(str(cleaned["password"])),
                apartment,
                cleaned.get("phone") or None,
                cleaned["receipts_email"] or None,
                1 if cleaned["receipts_consent"] else 0,
                utc_now_iso(),
            ),
        )
        connection.commit()
        row = connection.execute(
            """
            SELECT id, login, apartment, phone, receipts_email,
                   receipts_consent, is_admin, created_at
            FROM users WHERE id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:  # pragma: no cover
        raise RuntimeError("Не удалось прочитать созданного пользователя")
    return dict(row)


def get_user_by_login_key(
    db_path: str | Path, key: str
) -> list[dict[str, object]]:
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            "SELECT * FROM users WHERE login_key = ? ORDER BY id", (key,)
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def authenticate(
    db_path: str | Path, login: str, password: str
) -> dict[str, object] | None:
    rows = get_user_by_login_key(db_path, login_key(login))
    if not rows:
        return None
    if len(rows) == 1 and rows[0]["is_admin"]:
        row = rows[0]
        candidates = [password]
        if password.startswith("+7"):
            candidates.append("8" + password[2:])
        if not any(
            verify_password(candidate, str(row["password_hash"]))
            for candidate in candidates
        ):
            return None
    else:
        phone = normalize_phone(password)
        if not phone:
            return None
        matches = [
            row
            for row in rows
            if not row["is_admin"]
            and verify_password(phone, str(row["password_hash"]))
        ]
        if len(matches) != 1:
            return None
        row = matches[0]
    return {
        key: row[key]
        for key in (
            "id",
            "login",
            "apartment",
            "receipts_email",
            "receipts_consent",
            "is_admin",
            "created_at",
        )
    }


def get_user_by_id(db_path: str | Path, user_id: int) -> dict[str, object] | None:
    connection = open_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT id, login, apartment, phone, receipts_email,
                   receipts_consent, is_admin, created_at
            FROM users WHERE id = ?
            """,
            (user_id,),
        ).fetchone()
    finally:
        connection.close()
    return dict(row) if row is not None else None


def list_users(db_path: str | Path) -> list[dict[str, object]]:
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT id, login, apartment, phone, receipts_email,
                   receipts_consent, is_admin, created_at
            FROM users WHERE is_admin = 0 ORDER BY id
            """
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def list_residents(db_path: str | Path) -> list[dict[str, object]]:
    """Все зарегистрированные жители, отсортированные по квартире."""
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT u.id, u.login, u.apartment, u.phone,
                   u.receipts_email, u.receipts_consent, u.created_at
            FROM users u
            WHERE u.is_admin = 0
            ORDER BY u.id
            """
        ).fetchall()
    finally:
        connection.close()
    residents = [dict(row) for row in rows]
    residents.sort(key=lambda row: _apartment_sort_key(row.get("apartment")))
    return residents


def list_mailing_journal(
    db_path: str | Path,
) -> list[dict[str, object]]:
    """Квартиры и адреса для рассылки квитанций.

    Зарегистрированные жители попадают в журнал автоматически, если у них
    включено согласие на квитанции по почте. Адреса без регистрации хранятся
    в таблице mailing_recipients и добавляются администратором вручную.
    """
    connection = open_db(db_path)
    try:
        registered = connection.execute(
            """
            SELECT apartment, receipts_email
            FROM users
            WHERE is_admin = 0 AND receipts_consent = 1
            """
        ).fetchall()
        manual = connection.execute(
            "SELECT id, apartment, email FROM mailing_recipients"
        ).fetchall()
    finally:
        connection.close()

    entries: dict[tuple[str, str], dict[str, object]] = {}
    for row in registered:
        apartment = normalize_apartment(str(row["apartment"] or ""))
        email = str(row["receipts_email"] or "").strip()
        if not apartment or not email:
            continue
        key = (apartment, email.casefold())
        entries[key] = {
            "apartment": apartment,
            "email": email,
            "manual_id": None,
            "source": "profile",
        }
    for row in manual:
        apartment = normalize_apartment(str(row["apartment"] or ""))
        email = str(row["email"] or "").strip()
        if not apartment or not email:
            continue
        key = (apartment, email.casefold())
        manual_id = int(row["id"])
        if key in entries:
            entries[key]["manual_id"] = manual_id
        else:
            entries[key] = {
                "apartment": apartment,
                "email": email,
                "manual_id": manual_id,
                "source": "manual",
            }
    return sorted(
        entries.values(),
        key=lambda item: (
            _apartment_sort_key(item.get("apartment")),
            str(item.get("email") or "").casefold(),
        ),
    )


def create_mailing_recipient(
    db_path: str | Path,
    apartment: str,
    email: str,
) -> str | None:
    apartment_key = normalize_apartment(apartment)
    email_key = email.strip().casefold()
    for item in list_mailing_journal(db_path):
        if (
            normalize_apartment(str(item.get("apartment") or ""))
            == apartment_key
            and str(item.get("email") or "").strip().casefold() == email_key
        ):
            return "Такой адрес уже есть в журнале."
    connection = open_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO mailing_recipients
                (apartment, email, created_at)
            VALUES (?, ?, ?)
            """,
            (apartment_key, email.strip(), utc_now_iso()),
        )
        connection.commit()
    except sqlite3.IntegrityError:
        return "Такой адрес уже есть в журнале."
    finally:
        connection.close()
    return None


def delete_mailing_recipient(db_path: str | Path, recipient_id: int) -> bool:
    connection = open_db(db_path)
    try:
        cursor = connection.execute(
            "DELETE FROM mailing_recipients WHERE id = ?", (recipient_id,)
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def update_admin_profile(
    db_path: str | Path,
    *,
    new_password: str | None = None,
    receipts_email: str | None = None,
) -> None:
    """Сменить пароль и почту администратора."""
    connection = open_db(db_path)
    try:
        if new_password is not None:
            connection.execute(
                "UPDATE users SET password_hash = ? WHERE login_key = ? AND is_admin = 1",
                (hash_password(new_password), ADMIN_LOGIN),
            )
        if receipts_email is not None:
            connection.execute(
                "UPDATE users SET receipts_email = ? WHERE login_key = ? AND is_admin = 1",
                (receipts_email or None, ADMIN_LOGIN),
            )
        connection.commit()
    finally:
        connection.close()


def delete_user(db_path: str | Path, user_id: int) -> bool:
    connection = open_db(db_path)
    try:
        row = connection.execute(
            "SELECT is_admin FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row is None or row["is_admin"]:
            return False
        connection.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        connection.execute(
            "UPDATE messages SET user_id = NULL WHERE user_id = ?", (user_id,)
        )
        connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
        connection.commit()
        return True
    finally:
        connection.close()


def get_resident(db_path: str | Path, user_id: int) -> dict[str, object] | None:
    """Житель по id; None, если записи нет или это администратор."""
    connection = open_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT id, login, apartment, phone, receipts_email,
                   receipts_consent, is_admin, created_at
            FROM users WHERE id = ?
            """,
            (user_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None or row["is_admin"]:
        return None
    return dict(row)


def update_resident(
    db_path: str | Path,
    user_id: int,
    cleaned: dict[str, object],
) -> dict[str, object] | None:
    """Обновить данные жителя; None, если записи нет или это админ."""
    apartment = account_apartment(db_path, str(cleaned["login_key"]))
    if apartment is None:
        apartment = ""
    connection = open_db(db_path)
    try:
        row = connection.execute(
            "SELECT is_admin FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row is None or row["is_admin"]:
            return None
        connection.execute(
            """
            UPDATE users
            SET login = ?, login_key = ?, apartment = ?, phone = ?,
                password_hash = ?, receipts_email = ?, receipts_consent = ?
            WHERE id = ?
            """,
            (
                cleaned["login"],
                cleaned["login_key"],
                apartment or None,
                cleaned.get("phone") or None,
                hash_password(str(cleaned["password"])),
                cleaned["receipts_email"] or None,
                1 if cleaned["receipts_consent"] else 0,
                user_id,
            ),
        )
        connection.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        connection.commit()
        updated = connection.execute(
            """
            SELECT id, login, apartment, phone, receipts_email,
                   receipts_consent, is_admin, created_at
            FROM users WHERE id = ?
            """,
            (user_id,),
        ).fetchone()
    finally:
        connection.close()
    return dict(updated) if updated is not None else None


def create_session(db_path: str | Path, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    connection = open_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO sessions (token, user_id, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (
                token,
                user_id,
                now.isoformat(timespec="seconds"),
                expires.isoformat(timespec="seconds"),
            ),
        )
        connection.execute(
            "DELETE FROM sessions WHERE expires_at <= ?",
            (now.isoformat(timespec="seconds"),),
        )
        connection.commit()
    finally:
        connection.close()
    return token


def get_session_user(
    db_path: str | Path, token: str | None
) -> dict[str, object] | None:
    if not token:
        return None
    connection = open_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT u.id, u.login, u.apartment, u.receipts_email,
                   u.receipts_consent, u.is_admin, u.created_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ? AND s.expires_at > ?
            """,
            (token, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        ).fetchone()
    finally:
        connection.close()
    return dict(row) if row is not None else None


def delete_session(db_path: str | Path, token: str | None) -> None:
    if not token:
        return
    connection = open_db(db_path)
    try:
        connection.execute("DELETE FROM sessions WHERE token = ?", (token,))
        connection.commit()
    finally:
        connection.close()


def get_setting(db_path: str | Path, key: str) -> str:
    connection = open_db(db_path)
    try:
        row = connection.execute(
            "SELECT value FROM app_settings WHERE key = ?", (key,)
        ).fetchone()
    finally:
        connection.close()
    return str(row["value"]) if row is not None else ""


def set_setting(db_path: str | Path, key: str, value: str) -> None:
    connection = open_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        connection.commit()
    finally:
        connection.close()


def choose_folder_dialog() -> str | None:
    """Открыть системный выбор папки и вернуть путь."""
    if os.name != "nt":
        raise RuntimeError("Выбор папки поддерживается только в Windows.")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$d.Description = 'Выберите папку для квитанций и платежей';"
        "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
        "{ [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Write-Output $d.SelectedPath }"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-STA",
            "-Command",
            script,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        creationflags=flags,
    )
    if result.returncode != 0:
        raise RuntimeError("Не удалось открыть выбор папки.")
    path = result.stdout.strip().splitlines()
    return path[-1].strip() if path and path[-1].strip() else None


def choose_payment_file_dialog() -> str | None:
    """Открыть системный выбор файла реестра платежей."""
    if os.name != "nt":
        raise RuntimeError("Выбор файла поддерживается только в Windows.")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$d = New-Object System.Windows.Forms.OpenFileDialog;"
        "$d.Title = 'Выберите файл реестра платежей';"
        "$d.Filter = 'Реестр платежей (*.xlsx;*.xlsm)|*.xlsx;*.xlsm|Все файлы (*.*)|*.*';"
        "$d.Multiselect = $false;"
        "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
        "{ [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Write-Output $d.FileName }"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-STA",
            "-Command",
            script,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        creationflags=flags,
    )
    if result.returncode != 0:
        raise RuntimeError("Не удалось открыть выбор файла.")
    path = result.stdout.strip().splitlines()
    return path[-1].strip() if path and path[-1].strip() else None


def create_message(
    db_path: str | Path,
    user: dict[str, object],
    body: str,
) -> None:
    connection = open_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO messages (user_id, body, created_at)
            VALUES (?, ?, ?)
            """,
            (
                user["id"],
                body,
                utc_now_iso(),
            ),
        )
        connection.commit()
    finally:
        connection.close()


def get_admin_notification_email(db_path: str | Path) -> str:
    """Почта администратора, куда уходят сообщения жителей."""
    connection = open_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT receipts_email FROM users
            WHERE login_key = ? AND is_admin = 1
            """,
            (ADMIN_LOGIN,),
        ).fetchone()
    finally:
        connection.close()
    return str(row["receipts_email"] or "") if row is not None else ""


def build_admin_message_email(
    recipient: str,
    sender: str,
    user: dict[str, object],
    body: str,
) -> EmailMessage:
    apartment = str(user.get("apartment") or "—")
    login = str(user.get("login") or "—")
    phone = str(user.get("phone") or "—")
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = (
        f"Сообщение из личного кабинета — квартира {apartment}"
    )
    message.set_content(
        "\n".join(
            [
                "Сообщение из личного кабинета ТСЖ.",
                "",
                f"Квартира: {apartment}",
                f"Лицевой счет: {login}",
                f"Телефон: {phone}",
                f"Время: {datetime.now().astimezone().strftime('%d.%m.%Y %H:%M')}",
                "",
                "Текст сообщения:",
                body,
            ]
        )
    )
    return message


def send_admin_message_email(
    db_path: str | Path,
    user: dict[str, object],
    body: str,
) -> str | None:
    """Отправить сообщение на текущую почту администратора.

    Возвращает текст ошибки или None, если письмо отправлено.
    """
    recipient = get_admin_notification_email(db_path)
    if not recipient:
        return "У администратора не указана почта."

    host = os.environ.get("TSZH_SMTP_HOST", "").strip()
    username = os.environ.get("TSZH_SMTP_USER", "").strip()
    password = os.environ.get("TSZH_SMTP_PASSWORD", "")
    sender = os.environ.get("TSZH_SMTP_FROM", "").strip() or username
    if not host or not sender:
        return "SMTP не настроен: укажите TSZH_SMTP_HOST и TSZH_SMTP_FROM."
    if username and not password:
        return "SMTP не настроен: укажите TSZH_SMTP_PASSWORD."
    try:
        port = int(os.environ.get("TSZH_SMTP_PORT", "465"))
    except ValueError:
        return "SMTP: неверный порт."
    try:
        timeout = int(os.environ.get("TSZH_SMTP_TIMEOUT", "15"))
    except ValueError:
        timeout = 15
    security = os.environ.get("TSZH_SMTP_SECURITY", "ssl").strip().lower()
    message = build_admin_message_email(recipient, sender, user, body)
    context = ssl.create_default_context()

    try:
        if security == "ssl":
            with smtplib.SMTP_SSL(
                host, port, timeout=timeout, context=context
            ) as server:
                if username:
                    server.login(username, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                if security in {"starttls", "tls"}:
                    server.starttls(context=context)
                    server.ehlo()
                if username:
                    server.login(username, password)
                server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        return f"Не удалось отправить письмо: {exc}"
    return None


def _smtp_settings() -> tuple[dict[str, object] | None, str | None]:
    host = os.environ.get("TSZH_SMTP_HOST", "").strip()
    username = os.environ.get("TSZH_SMTP_USER", "").strip()
    password = os.environ.get("TSZH_SMTP_PASSWORD", "")
    sender = os.environ.get("TSZH_SMTP_FROM", "").strip() or username
    if not host or not sender:
        return None, "SMTP не настроен: укажите TSZH_SMTP_HOST и TSZH_SMTP_FROM."
    if username and not password:
        return None, "SMTP не настроен: укажите TSZH_SMTP_PASSWORD."
    try:
        port = int(os.environ.get("TSZH_SMTP_PORT", "465"))
    except ValueError:
        return None, "SMTP: неверный порт."
    try:
        timeout = int(os.environ.get("TSZH_SMTP_TIMEOUT", "15"))
    except ValueError:
        timeout = 15
    return {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "sender": sender,
        "timeout": timeout,
        "security": os.environ.get("TSZH_SMTP_SECURITY", "ssl")
        .strip()
        .lower(),
    }, None


def build_receipt_email(
    recipient: str,
    sender: str,
    receipt: dict[str, object],
    attachment: bytes,
) -> EmailMessage:
    period = str(receipt.get("period") or "")
    apartment = normalize_apartment(str(receipt.get("apartment") or ""))
    period_label = format_period(period)
    try:
        year, month = period.split("-")
        file_base = f"{month}.{year[-2:]}"
    except ValueError:
        file_base = "квитанция"
    filename = f"{file_base}-{apartment}.pdf"
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = (
        f"Квитанция за {period_label} — квартира {apartment}"
    )
    message.set_content(
        "\n".join(
            [
                "Здравствуйте!",
                "",
                f"Направляем квитанцию за {period_label} по квартире {apartment}.",
                f"Файл: {filename}",
                "",
                "ТСЖ «Волочаевская 17ж»",
            ]
        )
    )
    message.add_attachment(
        attachment,
        maintype="application",
        subtype="pdf",
        filename=filename,
    )
    return message


def send_receipt_emails(
    db_path: str | Path,
    loaded_receipts: list[dict[str, object]],
    *,
    receipts_dir: str | Path | None = None,
) -> dict[str, object]:
    """Отправить загруженные квитанции адресатам журнала рассылок."""
    if not loaded_receipts:
        return {"sent": 0, "failed": 0, "errors": []}
    recipients_by_apartment: dict[str, list[str]] = {}
    for item in list_mailing_journal(db_path):
        apartment = normalize_apartment(str(item.get("apartment") or ""))
        email = str(item.get("email") or "").strip()
        if apartment and email:
            recipients_by_apartment.setdefault(apartment, []).append(email)
    if not recipients_by_apartment:
        return {"sent": 0, "failed": 0, "errors": []}
    settings, error = _smtp_settings()
    if error:
        intended = sum(
            len(recipients_by_apartment.get(
                normalize_apartment(str(item.get("apartment") or "")), []
            ))
            for item in loaded_receipts
        )
        return {"sent": 0, "failed": intended, "errors": [error]}

    target_dir = (
        Path(receipts_dir) if receipts_dir is not None else RECEIPTS_DIR
    )
    messages: list[EmailMessage] = []
    errors: list[str] = []
    failed = 0
    for receipt in loaded_receipts:
        apartment = normalize_apartment(str(receipt.get("apartment") or ""))
        recipients = recipients_by_apartment.get(apartment, [])
        if not recipients:
            continue
        attachment_path = target_dir / str(receipt.get("stored_name") or "")
        try:
            attachment = attachment_path.read_bytes()
        except OSError:
            failed += len(recipients)
            errors.append(
                f"Не удалось прочитать квитанцию {apartment}."
            )
            continue
        for recipient in recipients:
            messages.append(
                build_receipt_email(
                    recipient,
                    str(settings["sender"]),
                    receipt,
                    attachment,
                )
            )
    if not messages:
        return {"sent": 0, "failed": failed, "errors": errors}

    sent = 0
    context = ssl.create_default_context()
    try:
        if settings["security"] == "ssl":
            with smtplib.SMTP_SSL(
                str(settings["host"]),
                int(settings["port"]),
                timeout=int(settings["timeout"]),
                context=context,
            ) as server:
                if settings["username"]:
                    server.login(
                        str(settings["username"]),
                        str(settings["password"]),
                    )
                for message in messages:
                    try:
                        server.send_message(message)
                        sent += 1
                    except (OSError, smtplib.SMTPException) as exc:
                        failed += 1
                        errors.append(str(exc))
        else:
            with smtplib.SMTP(
                str(settings["host"]),
                int(settings["port"]),
                timeout=int(settings["timeout"]),
            ) as server:
                server.ehlo()
                if settings["security"] in {"starttls", "tls"}:
                    server.starttls(context=context)
                    server.ehlo()
                if settings["username"]:
                    server.login(
                        str(settings["username"]),
                        str(settings["password"]),
                    )
                for message in messages:
                    try:
                        server.send_message(message)
                        sent += 1
                    except (OSError, smtplib.SMTPException) as exc:
                        failed += 1
                        errors.append(str(exc))
    except (OSError, smtplib.SMTPException) as exc:
        failed += len(messages) - sent
        errors.append(str(exc))
    return {"sent": sent, "failed": failed, "errors": errors}


def validate_contact_payload(
    payload: dict[str, object],
) -> tuple[dict[str, object], dict[str, str]]:
    role = str(payload.get("role") or "").strip()
    name = str(payload.get("name") or "").strip()
    phones_text = str(payload.get("phones") or "")
    show_max = str(payload.get("show_max") or "") in {"1", "on", "true"}
    errors: dict[str, str] = {}
    if not role:
        errors["role"] = "Укажите название контакта."
    elif len(role) > MAX_CONTACT_ROLE:
        errors["role"] = f"Название: не более {MAX_CONTACT_ROLE} символов."
    if len(name) > MAX_CONTACT_NAME:
        errors["name"] = f"Имя: не более {MAX_CONTACT_NAME} символов."

    phones: list[tuple[str, str]] = []
    for line in phones_text.splitlines():
        text = line.strip()
        if not text:
            continue
        display, tel = normalize_contact_phone(text)
        if not tel:
            errors["phones"] = (
                "Проверьте телефоны: 6 цифр для городского, "
                "10–11 для мобильного или 02."
            )
            break
        phones.append((display, tel))
    if not phones and "phones" not in errors:
        errors["phones"] = "Укажите хотя бы один телефон."
    elif len(phones) > MAX_CONTACT_PHONES:
        errors["phones"] = f"Не более {MAX_CONTACT_PHONES} телефонов."

    return (
        {
            "role": role,
            "name": name,
            "phones": phones,
            "show_max": show_max,
            "phones_text": phones_text,
        },
        errors,
    )


def list_contacts(db_path: str | Path) -> list[dict[str, object]]:
    connection = open_db(db_path)
    try:
        contacts = connection.execute(
            """
            SELECT id, role, name, show_max
            FROM contacts
            ORDER BY sort_order, id
            """
        ).fetchall()
        phones = connection.execute(
            """
            SELECT contact_id, phone, tel
            FROM contact_phones
            ORDER BY contact_id, sort_order, id
            """
        ).fetchall()
    finally:
        connection.close()
    phones_by_contact: dict[int, list[dict[str, str]]] = {}
    for row in phones:
        phones_by_contact.setdefault(int(row["contact_id"]), []).append(
            {"phone": str(row["phone"]), "tel": str(row["tel"])}
        )
    return [
        {
            "id": int(row["id"]),
            "role": str(row["role"]),
            "name": str(row["name"] or ""),
            "show_max": bool(row["show_max"]),
            "phones": phones_by_contact.get(int(row["id"]), []),
        }
        for row in contacts
    ]


def get_contact(db_path: str | Path, contact_id: int) -> dict[str, object] | None:
    return next(
        (item for item in list_contacts(db_path) if item["id"] == contact_id),
        None,
    )


def _write_contact_phones(
    connection: sqlite3.Connection,
    contact_id: int,
    phones: list[tuple[str, str]],
) -> None:
    connection.execute(
        "DELETE FROM contact_phones WHERE contact_id = ?", (contact_id,)
    )
    for index, (display, tel) in enumerate(phones):
        connection.execute(
            """
            INSERT INTO contact_phones (contact_id, phone, tel, sort_order)
            VALUES (?, ?, ?, ?)
            """,
            (contact_id, display, tel, index),
        )


def create_contact(db_path: str | Path, cleaned: dict[str, object]) -> int:
    connection = open_db(db_path)
    try:
        sort_order = int(
            connection.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM contacts"
            ).fetchone()[0]
        )
        cursor = connection.execute(
            """
            INSERT INTO contacts (role, name, show_max, sort_order, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                cleaned["role"],
                cleaned["name"],
                int(bool(cleaned.get("show_max"))),
                sort_order,
                utc_now_iso(),
            ),
        )
        contact_id = int(cursor.lastrowid)
        _write_contact_phones(connection, contact_id, cleaned["phones"])  # type: ignore[arg-type]
        connection.commit()
    finally:
        connection.close()
    return contact_id


def update_contact(
    db_path: str | Path, contact_id: int, cleaned: dict[str, object]
) -> bool:
    connection = open_db(db_path)
    try:
        existing = connection.execute(
            "SELECT 1 FROM contacts WHERE id = ?", (contact_id,)
        ).fetchone()
        if existing is None:
            return False
        connection.execute(
            """
            UPDATE contacts
            SET role = ?, name = ?, show_max = ?
            WHERE id = ?
            """,
            (
                cleaned["role"],
                cleaned["name"],
                int(bool(cleaned.get("show_max"))),
                contact_id,
            ),
        )
        _write_contact_phones(connection, contact_id, cleaned["phones"])  # type: ignore[arg-type]
        connection.commit()
    finally:
        connection.close()
    return True


def delete_contact(db_path: str | Path, contact_id: int) -> bool:
    connection = open_db(db_path)
    try:
        existing = connection.execute(
            "SELECT 1 FROM contacts WHERE id = ?", (contact_id,)
        ).fetchone()
        if existing is None:
            return False
        connection.execute(
            "DELETE FROM contact_phones WHERE contact_id = ?", (contact_id,)
        )
        connection.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
        connection.commit()
    finally:
        connection.close()
    return True


def parse_receipt_filename(filename: str) -> tuple[str, str] | None:
    """«01.26-1.pdf» → (квартира, период «2026-01»)."""
    match = RECEIPT_FILENAME_PATTERN.match(Path(filename).stem)
    if match is None:
        return None
    month = int(match.group(1))
    year_text = match.group(2)
    year = int(year_text)
    if len(year_text) == 2:
        year += 2000
    if not (1 <= month <= 12) or not (2000 <= year <= 2100):
        return None
    apartment = normalize_apartment(match.group(3))
    if not apartment:
        return None
    return apartment, f"{year:04d}-{month:02d}"


def list_resident_receipts(
    db_path: str | Path, apartment: object
) -> list[dict[str, object]]:
    apartment_key = normalize_apartment(apartment)
    if not apartment_key:
        return []
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT id, apartment, period, original_filename, stored_name,
                   file_size, uploaded_at
            FROM receipts
            WHERE apartment = ?
            ORDER BY period DESC, id DESC
            """,
            (apartment_key,),
        ).fetchall()
    finally:
        connection.close()
    return [
        {
            "id": int(row["id"]),
            "apartment": str(row["apartment"]),
            "period": str(row["period"]),
            "period_label": format_period(str(row["period"])),
            "original_filename": str(row["original_filename"]),
            "stored_name": str(row["stored_name"]),
            "file_size": int(row["file_size"]),
            "uploaded_at": str(row["uploaded_at"]),
        }
        for row in rows
    ]


def get_receipt(db_path: str | Path, receipt_id: int) -> dict[str, object] | None:
    connection = open_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT id, apartment, period, original_filename, stored_name,
                   file_size, uploaded_at
            FROM receipts WHERE id = ?
            """,
            (receipt_id,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "apartment": str(row["apartment"]),
        "period": str(row["period"]),
        "period_label": format_period(str(row["period"])),
        "original_filename": str(row["original_filename"]),
        "stored_name": str(row["stored_name"]),
        "file_size": int(row["file_size"]),
        "uploaded_at": str(row["uploaded_at"]),
    }


def list_receipt_upload_summary(
    db_path: str | Path,
) -> list[dict[str, object]]:
    """Сводка по загруженным месяцам для раздела «Загрузки»."""
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT period, COUNT(DISTINCT apartment) AS apartments,
                   MAX(uploaded_at) AS uploaded_at
            FROM receipts
            GROUP BY period
            ORDER BY period DESC
            """
        ).fetchall()
    finally:
        connection.close()
    return [
        {
            "period": str(row["period"]),
            "period_label": format_period(str(row["period"])),
            "apartments": int(row["apartments"]),
            "uploaded_at": str(row["uploaded_at"]),
        }
        for row in rows
    ]


def list_payment_upload_summary(
    db_path: str | Path,
) -> list[dict[str, object]]:
    """Загруженные месячные реестры платежей."""
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT period, imported_at, payments_count
            FROM payment_imports
            ORDER BY imported_at DESC, period DESC
            """
        ).fetchall()
    finally:
        connection.close()
    return [
        {
            "period": str(row["period"]),
            "period_label": format_period(str(row["period"])),
            "uploaded_at": str(row["imported_at"]),
            "payments_count": int(row["payments_count"]),
        }
        for row in rows
    ]


def list_upload_history(
    db_path: str | Path,
) -> list[dict[str, object]]:
    """Общий архив загрузок: квитанции и реестры платежей."""
    items: list[dict[str, object]] = []
    for item in list_receipt_upload_summary(db_path):
        items.append(
            {
                "kind": "Квитанция",
                "period": item["period"],
                "period_label": item["period_label"],
                "uploaded_at": item["uploaded_at"],
            }
        )
    for item in list_payment_upload_summary(db_path):
        items.append(
            {
                "kind": "Реестр платежей",
                "period": item["period"],
                "period_label": item["period_label"],
                "uploaded_at": item["uploaded_at"],
            }
        )
    return sorted(
        items,
        key=lambda item: (
            str(item.get("uploaded_at") or ""),
            str(item.get("period") or ""),
            str(item.get("kind") or ""),
        ),
        reverse=True,
    )


def account_core(value: object) -> str:
    """Выделить 6-значный корень лицевого счёта.

    Встречаются варианты:
    * 6 цифр — сам счёт;
    * 7 цифр — счёт + проверочная цифра;
    * 10 цифр — почтовый префикс + счёт;
    * 11 цифр — префикс + счёт + проверочная цифра.
    """
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 6:
        return digits
    if len(digits) == 7:
        return digits[:6]
    if len(digits) == 10:
        return digits[-6:]
    if len(digits) == 11:
        return digits[-7:-1]
    if len(digits) > 6:
        return digits[-6:]
    return digits


def _payment_period_from_title(title: object) -> str | None:
    """«Реестр платежей за ноябрь 2026 года» → «2026-11»."""
    months = {
        name: index + 1 for index, name in enumerate(MONTHS_NOMINATIVE)
    }
    match = re.search(
        r"за\s+([а-яё]+)\s+(\d{4})", str(title or ""), re.IGNORECASE
    )
    if not match:
        return None
    month = months.get(match.group(1).casefold())
    if month is None:
        return None
    return f"{match.group(2)}-{month:02d}"


def _payment_date_from_cell(value: object, period: str) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?", text)
    if not match:
        return None
    day = int(match.group(1))
    month = int(match.group(2))
    year_text = match.group(3)
    if year_text:
        year = int(year_text)
        if year < 100:
            year += 2000
    else:
        year = int(period[:4])
    try:
        return datetime(year, month, day).date().isoformat()
    except ValueError:
        return None


def _payment_amounts(value: object) -> list[float]:
    if value is None:
        return []
    if isinstance(value, (int, float)):
        amount = float(value)
        return [amount] if amount else []
    text = str(value).replace("\xa0", " ").strip()
    if not text:
        return []
    parts = re.split(r"\s{2,}", text)
    if len(parts) > 1:
        result: list[float] = []
        for part in parts:
            result.extend(_payment_amounts(part))
        return result
    compact = re.sub(r"\s+", "", text)
    match = re.fullmatch(r"-?\d+(?:[.,]\d+)?", compact)
    if not match:
        return []
    try:
        amount = float(compact.replace(",", "."))
    except ValueError:
        return []
    return [amount] if amount else []


def parse_payment_register_file(path: str | Path) -> dict[str, object] | None:
    """Прочитать один xlsx-реестр платежей Insoft.

    Возвращает период и строки платежей. Посторонние xlsx-файлы
    возвращают None, чтобы их можно было безопасно пропускать в папке.
    """
    from openpyxl import load_workbook

    source = Path(path)
    workbook = load_workbook(source, read_only=False, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        title = ""
        for row_index in range(1, min(sheet.max_row, 6) + 1):
            for col_index in range(1, min(sheet.max_column, 4) + 1):
                value = sheet.cell(row_index, col_index).value
                if isinstance(value, str) and "реестр платежей" in value.casefold():
                    title = value
                    break
            if title:
                break
        period = _payment_period_from_title(title)
        if period is None:
            return None

        def normalized(value: object) -> str:
            return re.sub(r"\s+", " ", str(value or "")).strip().casefold()

        header_row = 0
        columns: dict[str, int] = {}
        for row_index in range(1, min(sheet.max_row, 10) + 1):
            labels = {
                col_index: normalized(sheet.cell(row_index, col_index).value)
                for col_index in range(1, sheet.max_column + 1)
            }
            account_col = next(
                (
                    col
                    for col, label in labels.items()
                    if "№ лс" in label
                    or "№лс" in label
                    or "лицевой счет" in label
                    or "лиц. счет" in label
                ),
                None,
            )
            date_col = next(
                (col for col, label in labels.items() if "дата оплаты" in label),
                None,
            )
            utilities_col = next(
                (
                    col
                    for col, label in labels.items()
                    if "сод" in label and ("ку" in label or "жк" in label)
                ),
                None,
            )
            capital_col = next(
                (
                    col
                    for col, label in labels.items()
                    if "кап.рем" in label or "капрем" in label
                ),
                None,
            )
            if not all(
                (account_col, date_col, utilities_col, capital_col)
            ):
                continue
            header_row = row_index
            columns = {
                "account": account_col,
                "date": date_col,
                "utilities": utilities_col,
                "capital": capital_col,
                "bank": next(
                    (
                        col
                        for col, label in labels.items()
                        if "группа оплат" in label
                    ),
                    None,
                ),
                "month": next(
                    (
                        col
                        for col, label in labels.items()
                        if label == "месяц"
                    ),
                    None,
                ),
            }
            break
        if header_row == 0:
            return None

        rows: list[dict[str, object]] = []
        for row_index in range(header_row + 1, sheet.max_row + 1):
            account_value = sheet.cell(row_index, columns["account"]).value
            account6 = account_core(account_value)
            if len(account6) != 6:
                continue
            payment_date = _payment_date_from_cell(
                sheet.cell(row_index, columns["date"]).value, period
            )
            if payment_date is None:
                continue
            utility_values = _payment_amounts(
                sheet.cell(row_index, columns["utilities"]).value
            )
            capital_values = _payment_amounts(
                sheet.cell(row_index, columns["capital"]).value
            )
            if len(utility_values) > 1 and not capital_values:
                capital_values = utility_values[1:]
                utility_values = utility_values[:1]
            utility_amount = sum(utility_values)
            capital_amount = sum(capital_values)
            if not utility_amount and not capital_amount:
                continue
            bank = ""
            if columns["bank"] is not None:
                bank = str(
                    sheet.cell(row_index, columns["bank"]).value or ""
                ).strip()
            billing_period = ""
            if columns["month"] is not None:
                value = sheet.cell(row_index, columns["month"]).value
                billing_period = "" if value is None else str(value).strip()
            for category, amount in (
                ("utilities", utility_amount),
                ("capital", capital_amount),
            ):
                if not amount:
                    continue
                rows.append(
                    {
                        "account6": account6,
                        "payment_date": payment_date,
                        "category": category,
                        "amount": round(float(amount), 2),
                        "bank": bank,
                        "billing_period": billing_period,
                        "source_file": source.name,
                    }
                )
        return {"period": period, "rows": rows, "title": title}
    finally:
        workbook.close()


def import_payments_from_folder(
    db_path: str | Path,
    folder_path: str | Path,
) -> dict[str, object]:
    """Загрузить все реестры платежей из выбранной папки.

    Это только чтение xlsx-файлов. Повторная загрузка месяца заменяет
    ранее загруженные платежи этого месяца.
    """
    folder = Path(folder_path)
    if not folder.is_dir():
        raise FileNotFoundError("Папка с реестрами платежей не найдена.")
    files = sorted(
        (
            item
            for item in folder.iterdir()
            if item.is_file()
            and item.suffix.lower() in {".xlsx", ".xlsm"}
            and not item.name.startswith("~$")
        ),
        key=lambda item: item.name.casefold(),
    )
    by_period: dict[str, list[dict[str, object]]] = {}
    file_counts: dict[str, int] = {}
    for source in files:
        try:
            parsed = parse_payment_register_file(source)
        except Exception:
            continue
        if parsed is None:
            continue
        period = str(parsed["period"])
        if period < PAYMENTS_START_PERIOD:
            continue
        rows = list(parsed["rows"])
        if not rows:
            continue
        by_period.setdefault(period, []).extend(rows)
        file_counts[period] = file_counts.get(period, 0) + 1

    if not by_period:
        return {"periods": [], "files": 0, "payments": 0}
    connection = open_db(db_path)
    try:
        imported_at = utc_now_iso()
        for period, rows in sorted(by_period.items()):
            connection.execute(
                "DELETE FROM payments WHERE payment_month = ?", (period,)
            )
            connection.executemany(
                """
                INSERT INTO payments
                    (account6, payment_month, payment_date, category,
                     amount, bank, billing_period, source_file, imported_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        row["account6"],
                        period,
                        row["payment_date"],
                        row["category"],
                        row["amount"],
                        row["bank"],
                        row["billing_period"],
                        row["source_file"],
                        imported_at,
                    )
                    for row in rows
                ],
            )
            connection.execute(
                """
                INSERT INTO payment_imports
                    (period, imported_at, payments_count, files_count)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(period) DO UPDATE SET
                    imported_at = excluded.imported_at,
                    payments_count = excluded.payments_count,
                    files_count = excluded.files_count
                """,
                (
                    period,
                    imported_at,
                    len(rows),
                    file_counts.get(period, 0),
                ),
            )
        connection.commit()
    finally:
        connection.close()
    return {
        "periods": sorted(by_period),
        "files": sum(file_counts.values()),
        "payments": sum(len(rows) for rows in by_period.values()),
    }


def import_payments_from_file(
    db_path: str | Path,
    file_path: str | Path,
) -> dict[str, object]:
    """Загрузить один выбранный xlsx-реестр платежей."""
    source = Path(file_path)
    if not source.is_file():
        raise FileNotFoundError("Файл реестра платежей не найден.")
    parsed = parse_payment_register_file(source)
    if parsed is None:
        return {"periods": [], "files": 0, "payments": 0}
    period = str(parsed["period"])
    if period < PAYMENTS_START_PERIOD:
        return {"periods": [], "files": 0, "payments": 0}
    rows = list(parsed["rows"])
    if not rows:
        return {"periods": [], "files": 0, "payments": 0}
    connection = open_db(db_path)
    try:
        imported_at = utc_now_iso()
        connection.execute(
            "DELETE FROM payments WHERE payment_month = ?", (period,)
        )
        connection.executemany(
            """
            INSERT INTO payments
                (account6, payment_month, payment_date, category,
                 amount, bank, billing_period, source_file, imported_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    row["account6"],
                    period,
                    row["payment_date"],
                    row["category"],
                    row["amount"],
                    row["bank"],
                    row["billing_period"],
                    row["source_file"],
                    imported_at,
                )
                for row in rows
            ],
        )
        connection.execute(
            """
            INSERT INTO payment_imports
                (period, imported_at, payments_count, files_count)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(period) DO UPDATE SET
                imported_at = excluded.imported_at,
                payments_count = excluded.payments_count,
                files_count = 1
            """,
            (period, imported_at, len(rows)),
        )
        connection.commit()
    finally:
        connection.close()
    return {"periods": [period], "files": 1, "payments": len(rows)}


def get_uploads_folder(db_path: str | Path) -> str:
    """Одна папка для квитанций и реестров платежей."""
    for key in ("uploads_folder", "receipts_folder", "payments_folder"):
        value = get_setting(db_path, key)
        if value:
            return value
    return ""


def list_resident_payments(
    db_path: str | Path,
    account: object,
    *,
    start_period: str = PAYMENTS_START_PERIOD,
) -> list[dict[str, object]]:
    """Фактические платежи жителя, начиная с января 2026."""
    account6 = account_core(account)
    if len(account6) != 6:
        return []
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT payment_date, payment_month, category, amount, bank,
                   billing_period
            FROM payments
            WHERE account6 = ? AND payment_month >= ?
            ORDER BY payment_date DESC, id DESC
            """,
            (account6, start_period),
        ).fetchall()
    finally:
        connection.close()
    return [
        {
            "payment_date": str(row["payment_date"]),
            "payment_month": str(row["payment_month"]),
            "category": str(row["category"]),
            "amount": float(row["amount"]),
            "bank": str(row["bank"] or ""),
            "billing_period": str(row["billing_period"] or ""),
        }
        for row in rows
    ]


def import_receipts_from_folder(
    db_path: str | Path,
    folder_path: str | Path,
    *,
    receipts_dir: str | Path | None = None,
) -> dict[str, object]:
    """Проиндексировать PDF-квитанции из выбранной папки.

    Имя файла: «MM.YY-квартира.pdf», например «01.26-1.pdf».
    Файл сохраняется под новым именем; старый месяц остаётся в базе.
    """
    folder = Path(folder_path)
    if not folder.is_dir():
        raise FileNotFoundError("Папка с квитанциями не найдена.")
    target_dir = Path(receipts_dir) if receipts_dir is not None else RECEIPTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(
        (
            item
            for item in folder.iterdir()
            if item.is_file() and item.suffix.lower() == ".pdf"
        ),
        key=lambda item: item.name.casefold(),
    )

    loaded = 0
    skipped = 0
    periods: set[str] = set()
    errors: list[str] = []
    loaded_receipts: list[dict[str, object]] = []
    connection = open_db(db_path)
    try:
        for source in files:
            destination: Path | None = None
            parsed = parse_receipt_filename(source.name)
            if parsed is None:
                skipped += 1
                errors.append(f"{source.name}: неверное имя файла")
                continue
            apartment, period = parsed
            try:
                size = source.stat().st_size
                if size <= 0 or size > MAX_RECEIPT_FILE_BYTES:
                    raise ValueError("недопустимый размер")
                with source.open("rb") as handle:
                    if not handle.read(5).startswith(b"%PDF-"):
                        raise ValueError("файл не похож на PDF")
                stored_name = f"{secrets.token_hex(16)}.pdf"
                destination = target_dir / stored_name
                shutil.copy2(source, destination)
                previous = connection.execute(
                    """
                    SELECT stored_name FROM receipts
                    WHERE apartment = ? AND period = ?
                    """,
                    (apartment, period),
                ).fetchone()
                uploaded_at = utc_now_iso()
                connection.execute(
                    """
                    INSERT INTO receipts
                        (apartment, period, original_filename, stored_name,
                         file_size, uploaded_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(apartment, period) DO UPDATE SET
                        original_filename = excluded.original_filename,
                        stored_name = excluded.stored_name,
                        file_size = excluded.file_size,
                        uploaded_at = excluded.uploaded_at
                    """,
                    (
                        apartment,
                        period,
                        source.name,
                        stored_name,
                        size,
                        uploaded_at,
                    ),
                )
                connection.commit()
                if previous is not None and previous["stored_name"] != stored_name:
                    try:
                        (target_dir / str(previous["stored_name"])).unlink(
                            missing_ok=True
                        )
                    except OSError:
                        pass
                loaded += 1
                periods.add(period)
                loaded_receipts.append(
                    {
                        "apartment": apartment,
                        "period": period,
                        "original_filename": source.name,
                        "stored_name": stored_name,
                        "file_size": size,
                        "uploaded_at": uploaded_at,
                    }
                )
            except (OSError, sqlite3.Error, ValueError) as exc:
                skipped += 1
                errors.append(f"{source.name}: {exc}")
                try:
                    if destination is not None:
                        destination.unlink(missing_ok=True)
                except OSError:
                    pass
    finally:
        connection.close()
    return {
        "loaded": loaded,
        "loaded_receipts": loaded_receipts,
        "skipped": skipped,
        "periods": sorted(periods),
        "errors": errors[:20],
        "total_files": len(files),
    }


def import_uploads_from_folder(
    db_path: str | Path,
    folder_path: str | Path,
    *,
    receipts_dir: str | Path | None = None,
) -> dict[str, object]:
    """Загрузить из одной папки и квитанции, и реестры платежей."""
    folder = Path(folder_path)
    if not folder.is_dir():
        raise FileNotFoundError("Папка для загрузки не найдена.")
    receipts = import_receipts_from_folder(
        db_path, folder, receipts_dir=receipts_dir
    )
    payments = import_payments_from_folder(db_path, folder)
    return {"receipts": receipts, "payments": payments}


def list_messages(db_path: str | Path) -> list[dict[str, object]]:
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT m.id, m.body, m.created_at,
                   u.login, u.id AS user_id
            FROM messages m
            LEFT JOIN users u ON u.id = m.user_id
            ORDER BY m.id DESC
            """
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def list_user_messages(
    db_path: str | Path, user_id: int
) -> list[dict[str, object]]:
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT id, body, created_at
            FROM messages WHERE user_id = ? ORDER BY id DESC
            """,
            (user_id,),
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def create_announcement(
    db_path: str | Path,
    title: str,
    body: str,
    expires_at: str | None = None,
) -> int:
    connection = open_db(db_path)
    try:
        cursor = connection.execute(
            """
            INSERT INTO announcements (title, body, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (title, body, utc_now_iso(), expires_at),
        )
        connection.commit()
        return int(cursor.lastrowid)
    finally:
        connection.close()


def list_announcements(
    db_path: str | Path, limit: int | None = None
) -> list[dict[str, object]]:
    """Активные объявления: не удалённые и не истёкшие."""
    connection = open_db(db_path)
    try:
        query = (
            "SELECT id, title, body, created_at, expires_at, deleted_at "
            "FROM announcements "
            "WHERE deleted_at IS NULL "
            "AND (expires_at IS NULL OR datetime(expires_at) > datetime('now')) "
            "ORDER BY id DESC"
        )
        params: tuple[object, ...] = ()
        if limit is not None:
            query += " LIMIT ?"
            params = (limit,)
        rows = connection.execute(query, params).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def list_announcement_archive(db_path: str | Path) -> list[dict[str, object]]:
    """Все объявления, включая истёкшие и удалённые, от старых к новым."""
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            """
            SELECT id, title, body, created_at, expires_at, deleted_at
            FROM announcements
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def delete_announcement(db_path: str | Path, announcement_id: int) -> bool:
    """Убрать объявление с главной, сохранив его в архиве."""
    connection = open_db(db_path)
    try:
        cursor = connection.execute(
            """
            UPDATE announcements
            SET deleted_at = ?
            WHERE id = ? AND deleted_at IS NULL
            """,
            (utc_now_iso(), announcement_id),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


ANNOUNCEMENT_MONTHS = (
    "янв",
    "фев",
    "мар",
    "апр",
    "май",
    "июн",
    "июл",
    "авг",
    "сен",
    "окт",
    "ноя",
    "дек",
)


def public_announcements(db_path: str | Path, limit: int = 6) -> list[dict[str, object]]:
    """Объявления для главной страницы: без служебных полей."""
    result = []
    for row in list_announcements(db_path, limit=limit):
        created_at = str(row.get("created_at") or "")
        try:
            local = datetime.fromisoformat(
                created_at.replace("Z", "+00:00")
            ).astimezone()
            day = local.strftime("%d")
            month = ANNOUNCEMENT_MONTHS[local.month - 1]
        except (ValueError, IndexError):
            day = ""
            month = ""
        result.append(
            {
                "id": row["id"],
                "title": row["title"],
                "body": row["body"],
                "created_at": created_at,
                "day": day,
                "month": month,
            }
        )
    return result


def list_requests_for_apartment(
    db_path: str | Path, apartment: str
) -> list[dict[str, object]]:
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            f"SELECT {REQUEST_SELECT} FROM requests "
            "WHERE apartment = ? ORDER BY number DESC",
            (apartment,),
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def open_db(db_path: str | Path) -> sqlite3.Connection:
    """Открыть соединение с базой и включить разумные настройки."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def init_db(db_path: str | Path) -> None:
    """Создать или обновить схему SQLite, сохранив старые заявки."""
    connection = open_db(db_path)
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS requests (
                number      INTEGER PRIMARY KEY AUTOINCREMENT,
                apartment   TEXT,
                specialist  TEXT NOT NULL
                            CHECK (length(trim(specialist)) BETWEEN 1 AND 20),
                purpose     TEXT NOT NULL
                            CHECK (length(trim(purpose)) BETWEEN 1 AND 80),
                status      TEXT NOT NULL,
                created_at  TEXT NOT NULL,
                category    TEXT,
                summary     TEXT,
                requires_manual_review INTEGER,
                classification_status TEXT NOT NULL DEFAULT 'pending',
                classification_error TEXT,
                classified_at TEXT
            )
            """
        )

        # Миграция базы, созданной первой версией сервиса.
        existing_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(requests)").fetchall()
        }
        additions = {
            "apartment": "TEXT",
            "category": "TEXT",
            "summary": "TEXT",
            "requires_manual_review": "INTEGER",
            "classification_status": "TEXT NOT NULL DEFAULT 'pending'",
            "classification_error": "TEXT",
            "classified_at": "TEXT",
        }
        for name, definition in additions.items():
            if name not in existing_columns:
                connection.execute(
                    f"ALTER TABLE requests ADD COLUMN {name} {definition}"
                )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS classification_usage (
                day        TEXT PRIMARY KEY,
                attempts   INTEGER NOT NULL CHECK (attempts >= 0),
                updated_at TEXT NOT NULL
            )
            """
        )

        # Показания счётчиков: одна запись на квартиру, счётчик и месяц.
        # Повторная отправка в том же месяце исправляет предыдущее значение.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS meter_readings (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                apartment  TEXT NOT NULL,
                meter      TEXT NOT NULL
                           CHECK (meter IN ('cold_water', 'hot_water', 'electricity')),
                period     TEXT NOT NULL,
                value      REAL NOT NULL CHECK (value >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (apartment, meter, period)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS meter_readings_lookup
            ON meter_readings (apartment, meter, period DESC)
            """
        )

        # Показания, которые жители вводят на главной. Одна строка на
        # квартиру и месяц; повторная отправка обновляет значения и дату.
        submission_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(meter_submissions)"
            ).fetchall()
        }
        if submission_columns and "period" not in submission_columns:
            old_rows = connection.execute(
                """
                SELECT apartment, electricity, cold_water, hot_water, gas,
                       submitted_at
                FROM meter_submissions
                """
            ).fetchall()
            connection.execute("DROP TABLE IF EXISTS meter_submissions_new")
            connection.execute(
                """
                CREATE TABLE meter_submissions_new (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    apartment    TEXT NOT NULL,
                    period       TEXT NOT NULL,
                    electricity  REAL,
                    cold_water   REAL,
                    hot_water    REAL,
                    gas          REAL,
                    submitted_at TEXT NOT NULL,
                    UNIQUE (apartment, period)
                )
                """
            )
            for row in old_rows:
                try:
                    period = (
                        datetime.fromisoformat(
                            str(row["submitted_at"]).replace("Z", "+00:00")
                        )
                        .astimezone()
                        .strftime("%Y-%m")
                    )
                except ValueError:
                    period = current_period()
                connection.execute(
                    """
                    INSERT OR REPLACE INTO meter_submissions_new
                        (apartment, period, electricity, cold_water,
                         hot_water, gas, submitted_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["apartment"],
                        period,
                        row["electricity"],
                        row["cold_water"],
                        row["hot_water"],
                        row["gas"],
                        row["submitted_at"],
                    ),
                )
            connection.execute("DROP TABLE meter_submissions")
            connection.execute(
                "ALTER TABLE meter_submissions_new RENAME TO meter_submissions"
            )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS meter_submissions (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                apartment    TEXT NOT NULL,
                period       TEXT NOT NULL,
                electricity  REAL,
                cold_water   REAL,
                hot_water    REAL,
                gas          REAL,
                submitted_at TEXT NOT NULL,
                UNIQUE (apartment, period)
            )
            """
        )

        # Таблица соответствий «квартира — лицевой счёт» из файла
        # кв-л.сч.xlsx. Пересобирается при каждом запуске.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS account_map (
                apartment TEXT PRIMARY KEY,
                account   TEXT NOT NULL UNIQUE
            )
            """
        )

        # Пользователи, сессии, сообщения и объявления.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                login             TEXT NOT NULL,
                login_key         TEXT NOT NULL,
                password_hash     TEXT NOT NULL,
                apartment         TEXT,
                phone             TEXT,
                receipts_email    TEXT,
                receipts_consent  INTEGER NOT NULL DEFAULT 0,
                is_admin          INTEGER NOT NULL DEFAULT 0,
                created_at        TEXT NOT NULL
            )
            """
        )
        # Старая схема разрешала только одного жителя на лицевом счёте:
        # login_key был UNIQUE. Теперь на счёте может быть несколько
        # жителей, поэтому пересобираем таблицу с обычным индексом.
        user_indexes = connection.execute("PRAGMA index_list(users)").fetchall()
        if any(str(row["name"]).startswith("sqlite_autoindex") for row in user_indexes):
            user_columns = {
                row["name"]: row for row in connection.execute("PRAGMA table_info(users)").fetchall()
            }
            required = {
                "id", "login", "login_key", "password_hash", "apartment",
                "receipts_email", "receipts_consent", "is_admin", "created_at",
            }
            if required.issubset(user_columns):
                connection.execute("DROP TABLE IF EXISTS users_new")
                connection.execute(
                    """
                    CREATE TABLE users_new (
                        id                INTEGER PRIMARY KEY AUTOINCREMENT,
                        login             TEXT NOT NULL,
                        login_key         TEXT NOT NULL,
                        password_hash     TEXT NOT NULL,
                        apartment         TEXT,
                        phone             TEXT,
                        receipts_email    TEXT,
                        receipts_consent  INTEGER NOT NULL DEFAULT 0,
                        is_admin          INTEGER NOT NULL DEFAULT 0,
                        created_at        TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO users_new
                        (id, login, login_key, password_hash, apartment,
                         receipts_email, receipts_consent, is_admin, created_at)
                    SELECT id, login, login_key, password_hash, apartment,
                           receipts_email, receipts_consent, is_admin, created_at
                    FROM users
                    """
                )
                connection.execute("DROP TABLE users")
                connection.execute("ALTER TABLE users_new RENAME TO users")
        user_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(users)").fetchall()
        }
        for column, definition in (
            ("apartment", "TEXT"),
            ("phone", "TEXT"),
        ):
            if column not in user_columns:
                connection.execute(
                    f"ALTER TABLE users ADD COLUMN {column} {definition}"
                )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS users_login_key ON users (login_key)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token      TEXT PRIMARY KEY,
                user_id    INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS sessions_user
            ON sessions (user_id)
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER,
                apartment  TEXT,
                body       TEXT NOT NULL
                           CHECK (length(trim(body)) BETWEEN 1 AND 1000),
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS announcements (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                title      TEXT NOT NULL
                           CHECK (length(trim(title)) BETWEEN 1 AND 120),
                body       TEXT NOT NULL
                           CHECK (length(trim(body)) BETWEEN 1 AND 2000),
                created_at TEXT NOT NULL
            )
            """
        )
        announcement_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(announcements)"
            ).fetchall()
        }
        for column, definition in (
            ("expires_at", "TEXT"),
            ("deleted_at", "TEXT"),
        ):
            if column not in announcement_columns:
                connection.execute(
                    f"ALTER TABLE announcements ADD COLUMN {column} {definition}"
                )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS contacts (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                role       TEXT NOT NULL,
                name       TEXT NOT NULL DEFAULT '',
                show_max   INTEGER NOT NULL DEFAULT 0,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS contact_phones (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                contact_id INTEGER NOT NULL,
                phone      TEXT NOT NULL,
                tel        TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS contact_phones_contact
            ON contact_phones (contact_id)
            """
        )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS receipts (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                apartment         TEXT NOT NULL,
                period            TEXT NOT NULL,
                original_filename TEXT NOT NULL,
                stored_name       TEXT NOT NULL,
                file_size         INTEGER NOT NULL DEFAULT 0,
                uploaded_at       TEXT NOT NULL,
                UNIQUE (apartment, period)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS receipts_apartment_period
            ON receipts (apartment, period DESC)
            """
        )

        # Ручные адреса для рассылки квитанций. Адреса зарегистрированных
        # жителей с согласием добавляются в журнал из таблицы users.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS mailing_recipients (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                apartment  TEXT NOT NULL,
                email      TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (apartment, email)
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS mailing_recipients_apartment
            ON mailing_recipients (apartment)
            """
        )

        # Реестры платежей из Insoft: только фактические оплаты.
        # Капитальный ремонт хранится отдельными строками и не смешивается
        # с содержанием и коммунальными услугами.
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS payments (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                account6       TEXT NOT NULL,
                payment_month  TEXT NOT NULL,
                payment_date   TEXT NOT NULL,
                category       TEXT NOT NULL
                               CHECK (category IN ('utilities', 'capital')),
                amount         REAL NOT NULL,
                bank           TEXT NOT NULL DEFAULT '',
                billing_period TEXT,
                source_file    TEXT,
                imported_at    TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS payments_account_date
            ON payments (account6, payment_date DESC, id DESC)
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS payments_month
            ON payments (payment_month)
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_imports (
                period         TEXT PRIMARY KEY,
                imported_at    TEXT NOT NULL,
                payments_count INTEGER NOT NULL DEFAULT 0,
                files_count    INTEGER NOT NULL DEFAULT 0
            )
            """
        )

        contacts_seeded = connection.execute(
            "SELECT 1 FROM app_settings WHERE key = 'contacts_seeded'"
        ).fetchone()
        if contacts_seeded is None:
            has_contacts = connection.execute(
                "SELECT 1 FROM contacts LIMIT 1"
            ).fetchone()
            if has_contacts is None:
                for index, (role, name, phones, show_max) in enumerate(
                    DEFAULT_CONTACTS
                ):
                    cursor = connection.execute(
                        """
                        INSERT INTO contacts
                            (role, name, show_max, sort_order, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (role, name, int(show_max), index, utc_now_iso()),
                    )
                    contact_id = int(cursor.lastrowid)
                    for phone_index, phone in enumerate(phones):
                        display, tel = normalize_contact_phone(phone)
                        connection.execute(
                            """
                            INSERT INTO contact_phones
                                (contact_id, phone, tel, sort_order)
                            VALUES (?, ?, ?, ?)
                            """,
                            (contact_id, display, tel, phone_index),
                        )
            connection.execute(
                "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('contacts_seeded', '1')"
            )

        # Администратор создаётся сразу. Стартовый пароль берётся из
        # переменной TSZH_ADMIN_PASSWORD; если она не задана, генерируется
        # случайный пароль и выводится в консоль. После смены пароля в
        # админ-панели значение в базе не перезаписывается обратно.
        admin = connection.execute(
            "SELECT id, password_hash FROM users WHERE login_key = ?",
            (ADMIN_LOGIN,),
        ).fetchone()
        if admin is None:
            admin_password = os.environ.get(ADMIN_PASSWORD_ENV, "").strip()
            if not admin_password:
                admin_password = secrets.token_urlsafe(9)
                print(
                    "Создан администратор. Стартовый пароль: "
                    f"{admin_password} (задайте {ADMIN_PASSWORD_ENV}, "
                    "чтобы не генерировать его заново).",
                    file=sys.stderr,
                )
            connection.execute(
                """
                INSERT INTO users
                    (login, login_key, password_hash, apartment,
                     receipts_email, receipts_consent, is_admin, created_at)
                VALUES (?, ?, ?, NULL, NULL, 0, 1, ?)
                """,
                (
                    ADMIN_LOGIN,
                    ADMIN_LOGIN,
                    hash_password(admin_password),
                    utc_now_iso(),
                ),
            )

        # Если процесс остановили во время запроса к модели, не оставляем
        # заявку навсегда в состоянии processing. Автоматически не повторяем.
        connection.execute(
            """
            UPDATE requests
            SET classification_status = 'unavailable',
                classification_error = 'interrupted'
            WHERE classification_status = 'processing'
            """
        )
        connection.commit()
    finally:
        connection.close()


def normalize_apartment(value: object) -> str:
    """Привести номер квартиры к единому виду: «12», «12а»."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", "", value).strip().casefold()


def validate_apartment(value: object) -> tuple[str, str | None]:
    """Проверить номер квартиры. Возвращает значение и текст ошибки."""
    apartment = normalize_apartment(value)
    if not apartment:
        return "", "Укажите номер квартиры."
    if not APARTMENT_PATTERN.match(apartment):
        return apartment, "Номер квартиры: до 4 цифр, можно с буквой, например 12а."
    return apartment, None


def validate_request(payload: object) -> tuple[dict[str, str], dict[str, str]]:
    """Проверить данные заявки.

    Возвращает очищенные значения и словарь ошибок по полям. Проверка
    повторяется на сервере, даже если клиент уже проверил форму.
    """
    data = payload if isinstance(payload, dict) else {}
    errors: dict[str, str] = {}

    apartment, apartment_error = validate_apartment(data.get("apartment"))
    if apartment_error:
        errors["apartment"] = apartment_error

    raw_specialist = data.get("specialist")
    specialist = raw_specialist.strip() if isinstance(raw_specialist, str) else ""

    if not specialist:
        errors["specialist"] = "Выберите специалиста из списка."
    elif len(specialist) > MAX_SPECIALIST_LENGTH:
        errors["specialist"] = (
            f"Слишком длинное значение. Максимум "
            f"{MAX_SPECIALIST_LENGTH} символов."
        )
    else:
        canonical_specialist = SPECIALIST_BY_CASEFOLD.get(specialist.casefold())
        if canonical_specialist is None:
            errors["specialist"] = "Выберите специалиста из списка."
        else:
            specialist = canonical_specialist

    raw_purpose = data.get("purpose")
    purpose = raw_purpose.strip() if isinstance(raw_purpose, str) else ""

    if not purpose:
        errors["purpose"] = "Опишите цель обращения, вид работ или задайте вопрос."
    elif len(purpose) > MAX_PURPOSE_LENGTH:
        errors["purpose"] = (
            f"Сократите текст до {MAX_PURPOSE_LENGTH} символов "
            f"(сейчас {len(purpose)})."
        )

    return {
        "apartment": apartment,
        "specialist": specialist,
        "purpose": purpose,
    }, errors


def get_request(db_path: str | Path, number: int) -> dict[str, object] | None:
    """Прочитать одну заявку по номеру."""
    connection = open_db(db_path)
    try:
        row = connection.execute(
            f"SELECT {REQUEST_SELECT} FROM requests WHERE number = ?",
            (number,),
        ).fetchone()
    finally:
        connection.close()
    return dict(row) if row is not None else None


def serialize_request(row: dict[str, object]) -> dict[str, object]:
    """Подготовить заявку и результат классификации для браузера."""
    classification_status = str(row.get("classification_status") or "pending")
    reason = row.get("classification_error")
    requires_manual_review = row.get("requires_manual_review")
    return {
        "number": row["number"],
        "apartment": row.get("apartment") or "",
        "specialist": row["specialist"],
        "purpose": row["purpose"],
        "status": row["status"],
        "created_at": row["created_at"],
        "classification": {
            "status": classification_status,
            "category": row.get("category"),
            "summary": row.get("summary"),
            "requires_manual_review": (
                bool(requires_manual_review)
                if requires_manual_review is not None
                else None
            ),
            "reason": reason,
            "reason_text": (
                CLASSIFICATION_REASON_TEXT.get(str(reason)) if reason else None
            ),
            "retryable": classification_status in {"pending", "unavailable"},
            "classified_at": row.get("classified_at"),
        },
    }


def create_request(
    db_path: str | Path, apartment: str, specialist: str, purpose: str
) -> dict[str, object]:
    """Сохранить заявку жителя. Категорию позже определит админ-панель."""
    created_at = utc_now_iso()
    connection = open_db(db_path)
    try:
        cursor = connection.execute(
            """
            INSERT INTO requests
                (apartment, specialist, purpose, status, created_at,
                 classification_status, classification_error)
            VALUES (?, ?, ?, ?, ?, 'pending', NULL)
            """,
            (apartment, specialist, purpose, RECEIVED_STATUS, created_at),
        )
        connection.commit()
        row = connection.execute(
            f"SELECT {REQUEST_SELECT} FROM requests WHERE number = ?",
            (cursor.lastrowid,),
        ).fetchone()
    finally:
        connection.close()

    if row is None:  # pragma: no cover - защита от неожиданного состояния БД
        raise RuntimeError("Не удалось прочитать только что созданную заявку")
    return dict(row)


def list_requests(db_path: str | Path) -> list[dict[str, object]]:
    """Вернуть заявки, начиная с самой новой."""
    connection = open_db(db_path)
    try:
        rows = connection.execute(
            f"SELECT {REQUEST_SELECT} FROM requests ORDER BY number DESC"
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def current_period() -> str:
    """Текущий месяц (ГГГГ-ММ) по местному времени.

    Правило: таблица и Excel показывают только текущий месяц; при смене
    месяца старые строки остаются в базе, но не выводятся и не скачиваются.
    """
    return datetime.now().astimezone().strftime("%Y-%m")


def format_period(period: str) -> str:
    """«2026-12» → «декабрь 2026» для сообщений жителю."""
    try:
        year, month = period.split("-")
        month_name = MONTHS_NOMINATIVE[int(month) - 1]
    except (ValueError, IndexError):
        return period
    return f"{month_name} {year}"


def validate_meter_reading(
    payload: object,
) -> tuple[dict[str, object], dict[str, str]]:
    """Проверить показания счётчика до записи в базу."""
    data = payload if isinstance(payload, dict) else {}
    errors: dict[str, str] = {}

    apartment, apartment_error = validate_apartment(data.get("apartment"))
    if apartment_error:
        errors["apartment"] = apartment_error

    raw_meter = data.get("meter")
    meter = raw_meter.strip().casefold() if isinstance(raw_meter, str) else ""
    if meter not in METER_TYPES:
        errors["meter"] = "Выберите счётчик из списка."

    raw_value = data.get("value")
    value = 0.0
    if isinstance(raw_value, bool):
        value_text = ""
    elif isinstance(raw_value, (int, float)):
        value_text = str(raw_value)
    elif isinstance(raw_value, str):
        value_text = raw_value.strip().replace(",", ".")
    else:
        value_text = ""

    if not value_text:
        errors["value"] = "Введите текущее показание."
    elif not METER_VALUE_PATTERN.match(value_text):
        errors["value"] = "До 6 цифр до запятой и до 3 после. Например: 123,456."
    else:
        value = float(value_text)
        if value > MAX_METER_VALUE:
            errors["value"] = "Слишком большое показание. Проверьте цифры."

    return {"apartment": apartment, "meter": meter, "value": value}, errors


def get_previous_meter_reading(
    db_path: str | Path, apartment: str, meter: str, period: str
) -> dict[str, object] | None:
    """Последнее показание за более ранний месяц."""
    connection = open_db(db_path)
    try:
        row = connection.execute(
            """
            SELECT value, period
            FROM meter_readings
            WHERE apartment = ? AND meter = ? AND period < ?
            ORDER BY period DESC
            LIMIT 1
            """,
            (apartment, meter, period),
        ).fetchone()
    finally:
        connection.close()
    return dict(row) if row is not None else None


def save_meter_reading(
    db_path: str | Path,
    apartment: str,
    meter: str,
    period: str,
    value: float,
) -> tuple[dict[str, object], bool]:
    """Сохранить показание. Возвращает запись и признак «создано заново».

    Повторная отправка в том же месяце исправляет значение, а не создаёт
    вторую строку.
    """
    now = utc_now_iso()
    connection = open_db(db_path)
    try:
        existing = connection.execute(
            """
            SELECT id FROM meter_readings
            WHERE apartment = ? AND meter = ? AND period = ?
            """,
            (apartment, meter, period),
        ).fetchone()

        if existing is not None:
            connection.execute(
                "UPDATE meter_readings SET value = ?, updated_at = ? WHERE id = ?",
                (value, now, existing["id"]),
            )
            created = False
        else:
            connection.execute(
                """
                INSERT INTO meter_readings
                    (apartment, meter, period, value, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (apartment, meter, period, value, now, now),
            )
            created = True

        connection.commit()
        row = connection.execute(
            """
            SELECT apartment, meter, period, value, created_at, updated_at
            FROM meter_readings
            WHERE apartment = ? AND meter = ? AND period = ?
            """,
            (apartment, meter, period),
        ).fetchone()
    finally:
        connection.close()

    if row is None:  # pragma: no cover - защита от неожиданного состояния БД
        raise RuntimeError("Не удалось прочитать сохранённое показание")
    return serialize_meter_reading(dict(row)), created


def serialize_meter_reading(row: dict[str, object]) -> dict[str, object]:
    """Подготовить показание для браузера."""
    meter = str(row["meter"])
    period = str(row["period"])
    return {
        "apartment": row["apartment"],
        "meter": meter,
        "meter_label": METER_TYPES.get(meter, meter),
        "period": period,
        "period_label": format_period(period),
        "value": round(float(row["value"]), 3),
        "updated_at": row.get("updated_at"),
    }


def validate_meter_submission(
    payload: object,
) -> tuple[dict[str, object], dict[str, str]]:
    """Проверить показания, введённые жителем на главной странице."""
    data = payload if isinstance(payload, dict) else {}
    errors: dict[str, str] = {}

    apartment, apartment_error = validate_apartment(data.get("apartment"))
    if apartment_error:
        errors["apartment"] = apartment_error

    values: dict[str, object] = {}
    filled = 0
    for field, label in METER_SUBMISSION_FIELDS.items():
        raw = data.get(field)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            values[field] = None
            continue
        if isinstance(raw, bool):
            text = ""
        elif isinstance(raw, (int, float)):
            text = str(raw)
        elif isinstance(raw, str):
            text = raw.strip().replace(",", ".")
        else:
            text = ""
        if not text or not METER_VALUE_PATTERN.match(text):
            errors[field] = (
                f"{label}: до 6 цифр до запятой и до 3 после. "
                "Например: 123,456."
            )
            continue
        value = float(text)
        if value > MAX_METER_VALUE:
            errors[field] = f"{label}: слишком большое показание."
            continue
        values[field] = value
        filled += 1

    if not errors and filled == 0:
        errors["values"] = "Заполните хотя бы один счётчик."
    return {"apartment": apartment, **values}, errors


def save_meter_submission(
    db_path: str | Path, cleaned: dict[str, object]
) -> dict[str, object]:
    """Сохранить показания квартиры за текущий месяц.

    В одном месяце строка обновляется, в новом — добавляется. Старые месяцы
    остаются в базе, но не попадают в таблицу и Excel.
    """
    submitted_at = utc_now_iso()
    period = current_period()
    connection = open_db(db_path)
    try:
        connection.execute(
            """
            INSERT INTO meter_submissions
                (apartment, period, electricity, cold_water, hot_water,
                 gas, submitted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(apartment, period) DO UPDATE SET
                electricity = excluded.electricity,
                cold_water = excluded.cold_water,
                hot_water = excluded.hot_water,
                gas = excluded.gas,
                submitted_at = excluded.submitted_at
            """,
            (
                cleaned["apartment"],
                period,
                cleaned.get("electricity"),
                cleaned.get("cold_water"),
                cleaned.get("hot_water"),
                cleaned.get("gas"),
                submitted_at,
            ),
        )
        connection.commit()
        row = connection.execute(
            """
            SELECT apartment, period, electricity, cold_water, hot_water,
                   gas, submitted_at
            FROM meter_submissions
            WHERE apartment = ? AND period = ?
            """,
            (cleaned["apartment"], period),
        ).fetchone()
    finally:
        connection.close()
    if row is None:  # pragma: no cover
        raise RuntimeError("Не удалось прочитать сохранённые показания")
    return dict(row)


def _apartment_sort_key(apartment: object) -> tuple[int, str]:
    text = str(apartment or "")
    match = re.match(r"^(\d+)(.*)$", text)
    if match is None:
        return (10**9, text.casefold())
    return (int(match.group(1)), match.group(2).casefold())


def list_meter_submissions(
    db_path: str | Path, period: str | None = None
) -> list[dict[str, object]]:
    """Показания квартир; с period — только за указанный месяц."""
    connection = open_db(db_path)
    try:
        query = (
            "SELECT apartment, period, electricity, cold_water, hot_water, "
            "gas, submitted_at FROM meter_submissions"
        )
        params: tuple[object, ...] = ()
        if period is not None:
            query += " WHERE period = ?"
            params = (period,)
        rows = connection.execute(query, params).fetchall()
    finally:
        connection.close()
    return sorted(
        (dict(row) for row in rows),
        key=lambda row: _apartment_sort_key(row.get("apartment")),
    )


def build_meter_submissions_workbook(
    db_path: str | Path, period: str | None = None
) -> bytes:
    """Excel только за текущий месяц: старые месяцы не попадают."""
    from openpyxl import load_workbook

    if not METER_TEMPLATE_PATH.is_file():
        raise RuntimeError("Не найден шаблон таблицы показаний")
    period = period or current_period()
    workbook = load_workbook(METER_TEMPLATE_PATH)
    sheet = workbook.active
    if sheet.max_row > 1:
        sheet.delete_rows(2, sheet.max_row - 1)

    for row in list_meter_submissions(db_path, period=period):
        submitted_at = str(row.get("submitted_at") or "")
        try:
            submitted_date = datetime.fromisoformat(
                submitted_at.replace("Z", "+00:00")
            ).astimezone().date()
        except ValueError:
            submitted_date = datetime.now().astimezone().date()
        apartment = str(row.get("apartment") or "")
        try:
            apartment_value: object = int(apartment)
        except ValueError:
            apartment_value = apartment
        sheet.append(
            [
                submitted_date,
                apartment_value,
                row.get("electricity"),
                row.get("cold_water"),
                row.get("hot_water"),
                row.get("gas"),
            ]
        )
        sheet.cell(sheet.max_row, 1).number_format = "DD.MM.YYYY"

    for column, width in (
        ("A", 12),
        ("B", 12),
        ("C", 12),
        ("D", 12),
        ("E", 12),
        ("F", 12),
    ):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def claim_request_for_classification(db_path: str | Path, number: int) -> bool:
    """Захватить заявку, чтобы два запроса не классифицировали её сразу."""
    connection = open_db(db_path)
    try:
        cursor = connection.execute(
            """
            UPDATE requests
            SET classification_status = 'processing',
                classification_error = NULL
            WHERE number = ?
              AND classification_status IN ('pending', 'unavailable')
            """,
            (number,),
        )
        connection.commit()
        return cursor.rowcount == 1
    finally:
        connection.close()


def mark_classification_unavailable(
    db_path: str | Path, number: int, reason: str
) -> None:
    """Сохранить исходную заявку без результата классификации."""
    connection = open_db(db_path)
    try:
        connection.execute(
            """
            UPDATE requests
            SET category = NULL,
                summary = NULL,
                requires_manual_review = NULL,
                classification_status = 'unavailable',
                classification_error = ?,
                classified_at = NULL
            WHERE number = ?
            """,
            (reason, number),
        )
        connection.commit()
    finally:
        connection.close()


def save_classification_result(
    db_path: str | Path,
    number: int,
    category: str,
    summary: str,
    requires_manual_review: bool,
) -> None:
    """Записать успешную классификацию в ту же заявку."""
    requires_manual_review = bool(
        requires_manual_review or category == CATEGORY_OTHER
    )
    connection = open_db(db_path)
    try:
        connection.execute(
            """
            UPDATE requests
            SET category = ?,
                summary = ?,
                requires_manual_review = ?,
                classification_status = 'ready',
                classification_error = NULL,
                classified_at = ?,
                status = 'Классифицирована'
            WHERE number = ?
            """,
            (
                category,
                summary,
                1 if requires_manual_review else 0,
                utc_now_iso(),
                number,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def current_local_day() -> str:
    """Локальная календарная дата для дневного лимита."""
    return datetime.now().astimezone().date().isoformat()


def get_classification_usage(
    db_path: str | Path,
    day: str | None = None,
    limit: int = DAILY_CLASSIFICATION_LIMIT,
) -> dict[str, object]:
    """Прочитать счётчик попыток за локальный день."""
    day = day or current_local_day()
    connection = open_db(db_path)
    try:
        row = connection.execute(
            "SELECT attempts FROM classification_usage WHERE day = ?",
            (day,),
        ).fetchone()
    finally:
        connection.close()
    used = int(row["attempts"]) if row is not None else 0
    return {
        "date": day,
        "used": used,
        "limit": limit,
        "remaining": max(0, limit - used),
    }


def reserve_classification_attempt(
    db_path: str | Path,
    day: str,
    limit: int = DAILY_CLASSIFICATION_LIMIT,
) -> tuple[bool, int]:
    """Атомарно занять одну попытку. Неуспешный вызов тоже расходует попытку."""
    connection = open_db(db_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            INSERT OR IGNORE INTO classification_usage (day, attempts, updated_at)
            VALUES (?, 0, ?)
            """,
            (day, utc_now_iso()),
        )
        row = connection.execute(
            "SELECT attempts FROM classification_usage WHERE day = ?",
            (day,),
        ).fetchone()
        used = int(row["attempts"]) if row is not None else 0
        if used >= limit:
            connection.rollback()
            return False, used

        used += 1
        connection.execute(
            """
            UPDATE classification_usage
            SET attempts = ?, updated_at = ?
            WHERE day = ?
            """,
            (used, utc_now_iso(), day),
        )
        connection.commit()
        return True, used
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def classify_request(
    db_path: str | Path,
    number: int,
    classifier,
) -> dict[str, object] | None:
    """Классифицировать одну заявку. Новую заявку не создаёт.

    Возвращает обновлённую заявку. None означает, что заявки нет.
    """
    request = get_request(db_path, number)
    if request is None:
        return None
    if request["classification_status"] == "ready":
        return request
    if not claim_request_for_classification(db_path, number):
        return get_request(db_path, number)

    if classifier is None or not getattr(classifier, "configured", False):
        mark_classification_unavailable(db_path, number, "not_configured")
        return get_request(db_path, number)

    day = current_local_day()
    allowed, _used = reserve_classification_attempt(db_path, day)
    if not allowed:
        mark_classification_unavailable(db_path, number, "limit_reached")
        return get_request(db_path, number)

    try:
        content = classifier.classify(request["specialist"], request["purpose"])
        parsed = parse_classification(content)
    except ClassifierError as error:
        mark_classification_unavailable(db_path, number, error.code)
        print(
            f"[classify] Заявка № {number}: {error.code}",
            file=sys.stderr,
            flush=True,
        )
        return get_request(db_path, number)
    except Exception as error:  # pragma: no cover - защита от неожиданных сбоев
        mark_classification_unavailable(db_path, number, "internal_error")
        print(
            f"[classify] Заявка № {number}: internal_error "
            f"({type(error).__name__})",
            file=sys.stderr,
            flush=True,
        )
        return get_request(db_path, number)

    save_classification_result(
        db_path,
        number,
        str(parsed["category"]),
        str(parsed["summary"]),
        bool(parsed["requires_manual_review"]),
    )
    return get_request(db_path, number)


class RequestHandler(BaseHTTPRequestHandler):
    """HTTP-обработчик страницы и JSON API."""

    server_version = "TSZHRequests/1.0"
    protocol_version = "HTTP/1.1"

    # -- ответы ---------------------------------------------------------

    def _send_bytes(
        self,
        body: bytes,
        *,
        status: int = HTTPStatus.OK,
        content_type: str = "application/octet-stream",
        extra_headers: dict[str, str] | None = None,
        csp: str | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            csp
            or (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'"
            ),
        )
        if extra_headers:
            for name, value in extra_headers.items():
                self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(
        self,
        payload: object,
        *,
        status: int = HTTPStatus.OK,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        self._send_bytes(
            body,
            status=status,
            content_type="application/json; charset=utf-8",
            extra_headers=extra_headers,
        )

    def _send_error_page(self, status: int, message: str) -> None:
        body = (
            "<!doctype html><html lang='ru'><meta charset='utf-8'>"
            f"<title>{status}</title>"
            "<body>"
            f"<h1>{status}</h1><p>{message}</p>"
            "<p><a href='/'>Вернуться на главную</a></p></body></html>"
        ).encode("utf-8")
        self._send_bytes(body, status=status, content_type="text/html; charset=utf-8")

    # -- маршруты -------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - имя задано HTTP-сервером
        path = urlsplit(self.path).path

        if path == "/api/health":
            self._send_json({"status": "ok"})
            return

        if path == "/api/announcements":
            self._send_json(
                {
                    "announcements": public_announcements(
                        self.server.db_path  # type: ignore[attr-defined]
                    )
                }
            )
            return

        if path == "/api/contacts":
            self._send_json(
                {"contacts": list_contacts(self.server.db_path)}  # type: ignore[attr-defined]
            )
            return

        receipt_file_match = re.fullmatch(r"/cabinet/receipts/(\d+)/file", path)
        if receipt_file_match:
            user = self._current_user()
            if user is None:
                self._redirect("/login")
                return
            receipt = get_receipt(
                self.server.db_path,  # type: ignore[attr-defined]
                int(receipt_file_match.group(1)),
            )
            if receipt is None:
                self._send_error_page(
                    HTTPStatus.NOT_FOUND, "Квитанция не найдена."
                )
                return
            if not user.get("is_admin") and normalize_apartment(
                user.get("apartment")
            ) != receipt["apartment"]:
                self._send_error_page(
                    HTTPStatus.NOT_FOUND, "Квитанция не найдена."
                )
                return
            file_path = RECEIPTS_DIR / str(receipt["stored_name"])
            try:
                file_bytes = file_path.read_bytes()
            except OSError:
                self._send_error_page(
                    HTTPStatus.NOT_FOUND, "Файл квитанции не найден."
                )
                return
            self._send_bytes(
                file_bytes,
                content_type="application/pdf",
                extra_headers={
                    "Content-Disposition": (
                        f'inline; filename="receipt-{receipt["id"]}.pdf"'
                    ),
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
                csp="frame-ancestors 'self'",
            )
            return

        if path == "/admin/downloads/select-payment-file":
            user = self._current_user()
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user), status=HTTPStatus.FORBIDDEN
                )
                return
            try:
                file_path = choose_payment_file_dialog()
            except (RuntimeError, OSError, subprocess.SubprocessError):
                self.log_error(
                    "Не удалось открыть выбор файла платежей:\n%s",
                    traceback.format_exc(),
                )
                self._redirect("/admin/downloads?error=payment_file_picker")
                return
            if file_path:
                set_setting(
                    self.server.db_path,  # type: ignore[attr-defined]
                    "payments_file",
                    file_path,
                )
            self._redirect("/admin/downloads")
            return

        if path == "/admin/downloads/select-folder":
            user = self._current_user()
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user), status=HTTPStatus.FORBIDDEN
                )
                return
            try:
                folder = choose_folder_dialog()
            except (RuntimeError, OSError, subprocess.SubprocessError):
                self.log_error(
                    "Не удалось открыть выбор папки:\n%s",
                    traceback.format_exc(),
                )
                self._redirect("/admin/downloads?error=folder")
                return
            if folder:
                set_setting(
                    self.server.db_path,  # type: ignore[attr-defined]
                    "uploads_folder",
                    folder,
                )
                set_setting(
                    self.server.db_path,  # type: ignore[attr-defined]
                    "receipts_folder",
                    folder,
                )
                set_setting(
                    self.server.db_path,  # type: ignore[attr-defined]
                    "payments_folder",
                    folder,
                )
            self._redirect("/admin/downloads")
            return

        if path in {
            "/login",
            "/register",
            "/cabinet",
            "/cabinet/messages",
            "/cabinet/receipts",
            "/cabinet/pay",
            "/cabinet/payments",
            "/admin",
            "/admin/archive",
            "/admin/announcements",
            "/admin/messages",
            "/admin/downloads",
            "/admin/mailings",
            "/admin/users",
            "/admin/profile",
            "/admin/contacts",
            "/admin/meter-readings",
        }:
            self._handle_page_get(path)
            return

        contact_edit_match = re.fullmatch(r"/admin/contacts/(\d+)", path)
        if contact_edit_match:
            user = self._current_user()
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user), status=HTTPStatus.FORBIDDEN
                )
                return
            contact = get_contact(
                self.server.db_path,  # type: ignore[attr-defined]
                int(contact_edit_match.group(1)),
            )
            if contact is None:
                self._redirect("/admin/contacts?error=contact_not_found")
                return
            flash_kind, flash_text = self._flash_from_query(
                ok_messages={"contact_updated": "Контакт сохранён."},
                error_messages={
                    "contact_fields": "Проверьте поля формы.",
                },
            )
            self._send_html(
                pages.admin_contact_edit_page(
                    user,
                    contact=contact,
                    flash_kind=flash_kind,
                    flash_text=flash_text,
                )
            )
            return

        if path == "/admin/meter-readings.xlsx":
            user = self._current_user()
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user), status=HTTPStatus.FORBIDDEN
                )
                return
            try:
                workbook_bytes = build_meter_submissions_workbook(
                    self.server.db_path  # type: ignore[attr-defined]
                )
            except (RuntimeError, OSError, ImportError):
                self.log_error(
                    "Не удалось собрать Excel с показаниями:\n%s",
                    traceback.format_exc(),
                )
                self._send_error_page(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "Не удалось собрать таблицу показаний.",
                )
                return
            now = datetime.now()
            filename = f"{now.month:02d}.{now.year}-prilozhenie.xlsx"
            self._send_bytes(
                workbook_bytes,
                content_type="application/octet-stream",
                extra_headers={
                    "Content-Disposition": (
                        f'attachment; filename="{filename}"'
                    )
                },
            )
            return

        if path == "/logout":
            delete_session(
                self.server.db_path,  # type: ignore[attr-defined]
                self._session_token(),
            )
            self._redirect("/", cookie=self._expired_session_cookie())
            return

        static_file = STATIC_ROUTES.get(path)
        if static_file is None:
            self._send_error_page(HTTPStatus.NOT_FOUND, "Страница не найдена.")
            return

        try:
            body = static_file.read_bytes()
        except OSError:
            self.log_error("Не удалось прочитать файл %s", static_file)
            self._send_error_page(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "Не удалось открыть страницу сервиса.",
            )
            return

        self._send_bytes(
            body,
            content_type=CONTENT_TYPES.get(
                static_file.suffix, "application/octet-stream"
            ),
        )

    # -- личный кабинет и сессии ---------------------------------------

    def _send_html(
        self,
        html: str,
        *,
        status: int = HTTPStatus.OK,
        cookie: str | None = None,
    ) -> None:
        extra = {"Set-Cookie": cookie} if cookie else None
        self._send_bytes(
            html.encode("utf-8"),
            status=status,
            content_type="text/html; charset=utf-8",
            extra_headers=extra,
        )

    def _redirect(self, location: str, *, cookie: str | None = None) -> None:
        extra = {"Location": location}
        if cookie:
            extra["Set-Cookie"] = cookie
        self._send_bytes(
            b"",
            status=HTTPStatus.SEE_OTHER,
            content_type="text/plain; charset=utf-8",
            extra_headers=extra,
        )

    def _session_token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE)
        return morsel.value if morsel is not None else None

    def _current_user(self) -> dict[str, object] | None:
        return get_session_user(
            self.server.db_path,  # type: ignore[attr-defined]
            self._session_token(),
        )

    @staticmethod
    def _session_cookie(token: str) -> str:
        return (
            f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; "
            f"Max-Age={60 * 60 * 24 * SESSION_TTL_DAYS}"
        )

    @staticmethod
    def _expired_session_cookie() -> str:
        return f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"

    def _flash_from_query(
        self,
        *,
        ok_messages: dict[str, str],
        error_messages: dict[str, str],
    ) -> tuple[str | None, str | None]:
        query = parse_qs(urlsplit(self.path).query)
        ok = (query.get("ok") or [""])[0]
        error = (query.get("error") or [""])[0]
        if ok in ok_messages:
            return "success", ok_messages[ok]
        if error in error_messages:
            return "error", error_messages[error]
        return None, None

    def _handle_page_get(self, path: str) -> None:
        user = self._current_user()
        db_path = self.server.db_path  # type: ignore[attr-defined]

        if path == "/login":
            switch = (parse_qs(urlsplit(self.path).query).get("switch") or [""])[0] == "1"
            if user is not None and not switch:
                self._redirect("/admin" if user.get("is_admin") else "/cabinet")
                return
            self._send_html(
                pages.login_page(current_user=user if switch else None)
            )
            return

        if path == "/register":
            switch = (parse_qs(urlsplit(self.path).query).get("switch") or [""])[0] == "1"
            if user is not None and not switch:
                self._redirect("/admin" if user.get("is_admin") else "/cabinet")
                return
            self._send_html(
                pages.register_page(current_user=user if switch else None)
            )
            return

        if path == "/cabinet":
            if user is None:
                self._redirect("/login")
                return
            if user.get("is_admin"):
                self._redirect("/admin")
                return
            receipts = list_resident_receipts(db_path, user.get("apartment"))
            query = parse_qs(urlsplit(self.path).query)
            selected_id = (query.get("receipt") or [""])[0]
            selected_receipt = receipts[0] if receipts else None
            if selected_id:
                selected_receipt = next(
                    (
                        item
                        for item in receipts
                        if str(item.get("id")) == selected_id
                    ),
                    selected_receipt,
                )
            self._send_html(
                pages.cabinet_page(
                    user,
                    current_receipt=selected_receipt,
                    receipts=receipts,
                )
            )
            return

        if path == "/cabinet/messages":
            if user is None:
                self._redirect("/login")
                return
            if user.get("is_admin"):
                self._redirect("/admin")
                return
            flash_kind, flash_text = self._flash_from_query(
                ok_messages={"message_sent": "Сообщение отправлено."},
                error_messages={
                    "message_empty": "Введите текст сообщения.",
                    "message_long": "Сообщение слишком длинное.",
                    "mail_failed": (
                        "Сообщение сохранено, но письмо на почту не отправлено."
                    ),
                },
            )
            self._send_html(
                pages.cabinet_messages_page(
                    user,
                    messages=list_user_messages(db_path, int(user["id"])),
                    flash_kind=flash_kind,
                    flash_text=flash_text,
                )
            )
            return

        if path == "/cabinet/receipts":
            if user is None:
                self._redirect("/login")
                return
            if user.get("is_admin"):
                self._redirect("/admin")
                return
            receipts = list_resident_receipts(db_path, user.get("apartment"))
            self._send_html(
                pages.cabinet_receipts_page(
                    user, receipts=receipts[1:] if receipts else []
                )
            )
            return

        if path == "/cabinet/payments":
            if user is None:
                self._redirect("/login")
                return
            if user.get("is_admin"):
                self._redirect("/admin")
                return
            self._send_html(
                pages.cabinet_payments_page(
                    user,
                    payments=list_resident_payments(
                        db_path, user.get("login")
                    ),
                )
            )
            return

        if path == "/cabinet/pay":
            if user is None:
                self._redirect("/login")
                return
            if user.get("is_admin"):
                self._redirect("/admin")
                return
            receipts = list_resident_receipts(db_path, user.get("apartment"))
            if not receipts:
                self._redirect("/cabinet")
                return
            self._send_html(
                pages.cabinet_pay_page(user, receipt=receipts[0])
            )
            return

        if path == "/admin":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            self._send_html(pages.admin_page(user))
            return

        if path == "/admin/announcements":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            flash_kind, flash_text = self._flash_from_query(
                ok_messages={
                    "announcement_added": "Объявление опубликовано.",
                    "announcement_deleted": "Объявление убрано в архив.",
                },
                error_messages={
                    "announcement_fields": "Введите текст объявления.",
                    "announcement_not_found": "Объявление не найдено.",
                    "ttl_invalid": "Укажите срок от 1 часа до 365 дней.",
                },
            )
            self._send_html(
                pages.admin_announcements_page(
                    user,
                    announcements=list_announcements(db_path),
                    flash_kind=flash_kind,
                    flash_text=flash_text,
                )
            )
            return

        if path == "/admin/messages":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            self._send_html(
                pages.admin_messages_page(
                    user,
                    messages=list_messages(db_path),
                )
            )
            return

        if path == "/admin/users":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            flash_kind, flash_text = self._flash_from_query(
                ok_messages={
                    "user_deleted": "Житель удалён.",
                    "resident_updated": "Изменения сохранены.",
                },
                error_messages={
                    "user_not_found": "Житель не найден.",
                },
            )
            self._send_html(
                pages.admin_users_page(
                    user,
                    residents=list_residents(db_path),
                    flash_kind=flash_kind,
                    flash_text=flash_text,
                )
            )
            return

        if path == "/admin/contacts":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            flash_kind, flash_text = self._flash_from_query(
                ok_messages={
                    "contact_added": "Контакт добавлен.",
                    "contact_deleted": "Контакт удалён.",
                },
                error_messages={
                    "contact_not_found": "Контакт не найден.",
                },
            )
            self._send_html(
                pages.admin_contacts_page(
                    user,
                    contacts=list_contacts(db_path),
                    flash_kind=flash_kind,
                    flash_text=flash_text,
                )
            )
            return

        if path == "/admin/profile":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            flash_kind, flash_text = self._flash_from_query(
                ok_messages={"profile_updated": "Данные администратора сохранены."},
                error_messages={
                    "profile_fields": "Проверьте поля формы.",
                    "profile_wrong_password": "Текущий пароль неверен.",
                },
            )
            self._send_html(
                pages.admin_profile_page(
                    user,
                    flash_kind=flash_kind,
                    flash_text=flash_text,
                    min_password_length=MIN_PASSWORD_LENGTH,
                    max_password_length=MAX_PASSWORD_LENGTH,
                )
            )
            return

        if path == "/admin/downloads":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            flash_kind, flash_text = self._flash_from_query(
                ok_messages={},
                error_messages={
                    "folder": "Не удалось выбрать папку.",
                    "folder_missing": "Выберите папку или файл реестра платежей.",
                    "payment_file_picker": "Не удалось выбрать файл реестра платежей.",
                    "payment_file_missing": "Файл реестра платежей не найден.",
                    "no_upload_files": "В выбранной папке нет квитанций или реестров платежей.",
                    "uploads_error": "Не удалось загрузить файлы.",
                    "mail_failed": "Квитанции загружены, но письма не отправлены.",
                },
            )
            self._send_html(
                pages.admin_downloads_page(
                    user,
                    folder_path=get_uploads_folder(db_path),
                    payment_file_path=get_setting(db_path, "payments_file"),
                    flash_kind=flash_kind,
                    flash_text=flash_text,
                    upload_history=list_upload_history(db_path),
                )
            )
            return

        if path == "/admin/mailings":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            flash_kind, flash_text = self._flash_from_query(
                ok_messages={
                    "mailing_added": "Адрес добавлен в журнал.",
                    "mailing_deleted": "Адрес удалён из журнала.",
                },
                error_messages={
                    "mailing_not_found": "Адрес не найден.",
                    "mailing_fields": "Проверьте поля формы.",
                },
            )
            self._send_html(
                pages.admin_mailings_page(
                    user,
                    recipients=list_mailing_journal(db_path),
                    flash_kind=flash_kind,
                    flash_text=flash_text,
                )
            )
            return

        if path == "/admin/archive":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            self._send_html(
                pages.archive_page(
                    user,
                    announcements=list_announcement_archive(db_path),
                )
            )
            return

        if path == "/admin/meter-readings":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user),
                    status=HTTPStatus.FORBIDDEN,
                )
                return
            self._send_html(
                pages.readings_page(
                    user,
                    rows=list_meter_submissions(
                    db_path, period=current_period()
                ),
                )
            )
            return

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def _read_json_payload(self, body: bytes) -> object | None:
        """Разобрать JSON формы; при ошибке ответить и вернуть None."""
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(
                {
                    "message": (
                        "Не удалось прочитать данные формы. "
                        "Обновите страницу и попробуйте ещё раз."
                    )
                },
                status=HTTPStatus.BAD_REQUEST,
            )
            return None

    def _handle_create_request(self, payload: object) -> None:
        """Сохранить заявку жителя. ИИ на этом этапе не вызывается."""
        cleaned, errors = validate_request(payload)
        if errors:
            self._send_json(
                {"message": "Проверьте заполнение полей.", "errors": errors},
                status=HTTPStatus.BAD_REQUEST,
            )
            return

        try:
            request = create_request(
                self.server.db_path,  # type: ignore[attr-defined]
                cleaned["apartment"],
                cleaned["specialist"],
                cleaned["purpose"],
            )
        except sqlite3.Error:
            self.log_error("Ошибка записи в SQLite:\n%s", traceback.format_exc())
            self._send_json(
                {"message": "Не удалось сохранить заявку. Попробуйте ещё раз."},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        self._send_json(
            {"request": serialize_request(request)},
            status=HTTPStatus.CREATED,
        )

    def _handle_meter_reading(self, payload: object) -> None:
        """Сохранить показания счётчика за текущий месяц."""
        cleaned, errors = validate_meter_reading(payload)
        if errors:
            self._send_json(
                {"message": "Проверьте заполнение полей.", "errors": errors},
                status=HTTPStatus.BAD_REQUEST,
            )
            return

        period = current_period()
        apartment = str(cleaned["apartment"])
        meter = str(cleaned["meter"])
        value = float(cleaned["value"])  # type: ignore[arg-type]

        try:
            previous = get_previous_meter_reading(
                self.server.db_path,  # type: ignore[attr-defined]
                apartment,
                meter,
                period,
            )
            if previous is not None and value < float(previous["value"]):
                self._send_json(
                    {
                        "message": "Проверьте показание.",
                        "errors": {
                            "value": (
                                "Показание меньше предыдущего. "
                                "Проверьте цифры на счётчике."
                            )
                        },
                    },
                    status=HTTPStatus.BAD_REQUEST,
                )
                return

            reading, created = save_meter_reading(
                self.server.db_path,  # type: ignore[attr-defined]
                apartment,
                meter,
                period,
                value,
            )
        except sqlite3.Error:
            self.log_error(
                "Ошибка сохранения показаний:\n%s", traceback.format_exc()
            )
            self._send_json(
                {"message": "Не удалось сохранить показания. Попробуйте ещё раз."},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        action = "приняты" if created else "обновлены"
        self._send_json(
            {
                "message": f"Показания за {format_period(period)} {action}.",
                "reading": reading,
            },
            status=HTTPStatus.CREATED if created else HTTPStatus.OK,
        )

    def _handle_meter_submission(self, payload: object) -> None:
        """Сохранить все заполненные счётчики одной квартиры."""
        cleaned, errors = validate_meter_submission(payload)
        if errors:
            self._send_json(
                {"message": "Проверьте показания.", "errors": errors},
                status=HTTPStatus.BAD_REQUEST,
            )
            return
        try:
            submission = save_meter_submission(
                self.server.db_path,  # type: ignore[attr-defined]
                cleaned,
            )
        except sqlite3.Error:
            self.log_error(
                "Ошибка сохранения показаний:\n%s", traceback.format_exc()
            )
            self._send_json(
                {"message": "Не удалось сохранить показания. Попробуйте ещё раз."},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        self._send_json(
            {
                "message": (
                    f"Показания за квартиру {submission['apartment']} сохранены."
                ),
                "submission": {
                    "apartment": submission["apartment"],
                    "electricity": submission["electricity"],
                    "cold_water": submission["cold_water"],
                    "hot_water": submission["hot_water"],
                    "gas": submission["gas"],
                    "submitted_at": submission["submitted_at"],
                },
            },
            status=HTTPStatus.CREATED,
        )

    def _handle_update_resident(self, user_id: int, payload: object) -> None:
        """Сохранить отредактированную в таблице строку жителя."""
        user = self._current_user()
        if user is None:
            self._send_json(
                {"message": "Требуется вход."}, status=HTTPStatus.UNAUTHORIZED
            )
            return
        if not user.get("is_admin"):
            self._send_json(
                {"message": "Только для администратора."},
                status=HTTPStatus.FORBIDDEN,
            )
            return
        cleaned, errors = validate_registration(payload)
        if errors:
            self._send_json(
                {"message": "Проверьте поля.", "errors": errors},
                status=HTTPStatus.BAD_REQUEST,
            )
            return
        db_path = self.server.db_path  # type: ignore[attr-defined]
        if get_resident(db_path, user_id) is None:
            self._send_json(
                {"message": "Житель не найден."},
                status=HTTPStatus.NOT_FOUND,
            )
            return
        if account_apartment(db_path, str(cleaned["login_key"])) is None:
            self._send_json(
                {
                    "message": "Проверьте поля.",
                    "errors": {
                        "login": (
                            "Лицевой счёт не найден. Проверьте номер "
                            "или обратитесь в правление ТСЖ."
                        )
                    },
                },
                status=HTTPStatus.BAD_REQUEST,
            )
            return
        # Нельзя занять пару «счёт + телефон», которой владеет другой житель.
        existing = get_user_by_login_key(db_path, str(cleaned["login_key"]))
        if any(
            row.get("phone") == cleaned.get("phone") and row.get("id") != user_id
            for row in existing
        ):
            self._send_json(
                {
                    "message": "Проверьте поля.",
                    "errors": {
                        "phone": (
                            "Этот телефон уже зарегистрирован "
                            "на данном лицевом счёте."
                        )
                    },
                },
                status=HTTPStatus.BAD_REQUEST,
            )
            return
        updated = update_resident(db_path, user_id, cleaned)
        if updated is None:
            self._send_json(
                {"message": "Житель не найден."}, status=HTTPStatus.NOT_FOUND
            )
            return
        self._send_json(
            {
                "message": "Изменения сохранены.",
                "resident": {
                    "id": updated["id"],
                    "apartment": updated["apartment"],
                    "login": updated["login"],
                    "phone": updated["phone"],
                    "receipts_email": updated["receipts_email"],
                    "receipts_consent": updated["receipts_consent"],
                },
            },
        )

    def do_POST(self) -> None:  # noqa: N802
        body = self._read_request_body()
        if body is None:
            return

        path = urlsplit(self.path).path

        if path in {
            "/api/requests",
            "/api/meter-readings",
            "/api/meter-submissions",
        }:
            payload = self._read_json_payload(body)
            if payload is None:
                return
            if path == "/api/requests":
                self._handle_create_request(payload)
            elif path == "/api/meter-readings":
                self._handle_meter_reading(payload)
            else:
                self._handle_meter_submission(payload)
            return

        admin_api_match = re.fullmatch(r"/api/admin/users/(\d+)", path)
        if admin_api_match:
            payload = self._read_json_payload(body)
            if payload is None:
                return
            self._handle_update_resident(
                int(admin_api_match.group(1)), payload
            )
            return

        form_paths = {
            "/login",
            "/register",
            "/logout",
            "/cabinet/messages",
            "/admin/announcements",
            "/admin/profile",
            "/admin/contacts",
            "/admin/downloads/upload",
            "/admin/mailings/add",
        }
        is_action = re.fullmatch(
            r"/admin/(?:users/\d+/delete|announcements/\d+/delete|contacts/\d+(?:/delete)?|mailings/\d+/delete)",
            path,
        )
        if path in form_paths or is_action:
            self._handle_form_post(path, body)
            return

        self._send_json(
            {"error": "Страница не найдена."}, status=HTTPStatus.NOT_FOUND
        )

    def _read_form(self, body: bytes) -> dict[str, str] | None:
        try:
            values = parse_qs(body.decode("utf-8"), keep_blank_values=True)
        except UnicodeDecodeError:
            self._send_html(
                "<!doctype html><meta charset='utf-8'>"
                "<p>Не удалось прочитать форму.</p>",
                status=HTTPStatus.BAD_REQUEST,
            )
            return None
        return {key: items[-1] for key, items in values.items()}

    def _handle_form_post(self, path: str, body: bytes) -> None:
        db_path = self.server.db_path  # type: ignore[attr-defined]
        form = self._read_form(body)
        if form is None:
            return

        if path == "/login":
            login_value = form.get("login", "")
            password = form.get("password", "")
            user = authenticate(db_path, login_value, password) if login_value else None
            if user is None:
                self._send_html(
                    pages.login_page(
                        error="Неверный лицевой счёт или телефон.",
                        login_value=login_value,
                    )
                )
                return
            token = create_session(db_path, int(user["id"]))
            delete_session(db_path, self._session_token())
            target = "/admin" if user.get("is_admin") else "/cabinet"
            self._redirect(target, cookie=self._session_cookie(token))
            return

        if path == "/register":
            values = {
                "login": form.get("login", ""),
                "phone": form.get("phone", ""),
                "receipts_email": form.get("receipts_email", ""),
                "receipts_consent": "1" if form.get("receipts_consent") else "",
            }
            cleaned, errors = validate_registration(form)
            if not errors:
                if account_apartment(db_path, str(cleaned["login_key"])) is None:
                    errors["login"] = (
                        "Лицевой счёт не найден. Проверьте номер "
                        "или обратитесь в правление ТСЖ."
                    )
            if not errors:
                existing = get_user_by_login_key(
                    db_path, str(cleaned["login_key"])
                )
                if any(
                    row.get("phone") == cleaned.get("phone")
                    for row in existing
                ):
                    errors["phone"] = (
                        "Этот телефон уже зарегистрирован на данном "
                        "лицевом счёте."
                    )
            if errors:
                self._send_html(
                    pages.register_page(values=values, errors=errors),
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            try:
                user = create_user(db_path, cleaned)
            except sqlite3.IntegrityError:  # pragma: no cover
                errors["login"] = (
                    "Не удалось завершить регистрацию. Попробуйте ещё раз."
                )
                self._send_html(
                    pages.register_page(values=values, errors=errors),
                    status=HTTPStatus.CONFLICT,
                )
                return
            token = create_session(db_path, int(user["id"]))
            delete_session(db_path, self._session_token())
            self._redirect("/cabinet", cookie=self._session_cookie(token))
            return

        if path == "/logout":
            delete_session(db_path, self._session_token())
            self._redirect("/", cookie=self._expired_session_cookie())
            return

        user = self._current_user()

        if path == "/cabinet/messages":
            if user is None:
                self._redirect("/login")
                return
            if user.get("is_admin"):
                self._redirect("/admin")
                return
            message = form.get("body", "").strip()
            if not message:
                self._redirect("/cabinet/messages?error=message_empty")
                return
            if len(message) > MAX_MESSAGE_LENGTH:
                self._redirect("/cabinet/messages?error=message_long")
                return
            create_message(db_path, user, message)
            mail_error = send_admin_message_email(db_path, user, message)
            if mail_error:
                self.log_error("SMTP: %s", mail_error)
                self._redirect(
                    "/cabinet/messages?error=mail_failed"
                )
                return
            self._redirect("/cabinet/messages?ok=message_sent")
            return

        if user is None:
            self._redirect("/login")
            return
        if not user.get("is_admin"):
            self._send_html(
                pages.forbidden_page(user), status=HTTPStatus.FORBIDDEN
            )
            return

        if path == "/admin/mailings/add":
            apartment, apartment_error = validate_apartment(
                form.get("apartment", "")
            )
            email, email_error = validate_email(form.get("email", ""))
            errors: dict[str, str] = {}
            if apartment_error:
                errors["apartment"] = apartment_error
            if email_error:
                errors["email"] = email_error
            if not errors:
                duplicate = create_mailing_recipient(
                    db_path, apartment, email
                )
                if duplicate:
                    errors["email"] = duplicate
            if errors:
                self._send_html(
                    pages.admin_mailings_page(
                        user,
                        recipients=list_mailing_journal(db_path),
                        values=form,
                        errors=errors,
                    ),
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            self._redirect("/admin/mailings?ok=mailing_added")
            return

        if path == "/admin/downloads/upload":
            folder_path = get_uploads_folder(db_path)
            folder_exists = bool(folder_path and Path(folder_path).is_dir())
            payment_file = get_setting(db_path, "payments_file")
            if not folder_exists and not payment_file:
                self._redirect("/admin/downloads?error=folder_missing")
                return
            if payment_file and not Path(payment_file).is_file():
                self._redirect("/admin/downloads?error=payment_file_missing")
                return
            receipts_loaded = 0
            payments_loaded = False
            mail_result: dict[str, object] = {
                "sent": 0,
                "failed": 0,
                "errors": [],
            }
            try:
                if folder_exists:
                    receipts_result = import_receipts_from_folder(
                        db_path, folder_path
                    )
                    receipts_loaded = int(
                        receipts_result.get("loaded", 0)
                    )
                if payment_file:
                    payments_result = import_payments_from_file(
                        db_path, payment_file
                    )
                elif folder_exists:
                    payments_result = import_payments_from_folder(
                        db_path, folder_path
                    )
                payments_loaded = bool(
                    payments_result.get("periods")
                )
            except (OSError, ValueError, sqlite3.Error):
                self.log_error(
                    "Не удалось загрузить квитанции и платежи:\n%s",
                    traceback.format_exc(),
                )
                self._redirect("/admin/downloads?error=uploads_error")
                return
            if receipts_loaded:
                try:
                    mail_result = send_receipt_emails(
                        db_path,
                        list(receipts_result.get("loaded_receipts", [])),
                    )
                except Exception:
                    self.log_error(
                        "Не удалось отправить квитанции:\n%s",
                        traceback.format_exc(),
                    )
                    mail_result = {
                        "sent": 0,
                        "failed": receipts_loaded,
                        "errors": ["Не удалось выполнить рассылку."],
                    }
                if mail_result.get("errors"):
                    self.log_error(
                        "Рассылка квитанций: %s",
                        "; ".join(
                            str(item)
                            for item in mail_result.get("errors", [])[:5]
                        ),
                    )
            if not receipts_loaded and not payments_loaded:
                self._redirect("/admin/downloads?error=no_upload_files")
                return
            if mail_result.get("failed"):
                self._redirect("/admin/downloads?error=mail_failed")
                return
            self._redirect("/admin/downloads")
            return

        if path == "/admin/contacts":
            cleaned, errors = validate_contact_payload(form)
            if errors:
                self._send_html(
                    pages.admin_contacts_page(
                        user,
                        contacts=list_contacts(db_path),
                        values=form,
                        errors=errors,
                    ),
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            create_contact(db_path, cleaned)
            self._redirect("/admin/contacts?ok=contact_added")
            return

        contact_match = re.fullmatch(
            r"/admin/contacts/(\d+)(/delete)?", path
        )
        if contact_match:
            contact_id = int(contact_match.group(1))
            if contact_match.group(2):
                if delete_contact(db_path, contact_id):
                    self._redirect(
                        "/admin/contacts?ok=contact_deleted"
                    )
                else:
                    self._redirect(
                        "/admin/contacts?error=contact_not_found"
                    )
                return
            contact = get_contact(db_path, contact_id)
            if contact is None:
                self._redirect(
                    "/admin/contacts?error=contact_not_found"
                )
                return
            cleaned, errors = validate_contact_payload(form)
            if errors:
                self._send_html(
                    pages.admin_contact_edit_page(
                        user,
                        contact=contact,
                        values=form,
                        errors=errors,
                    ),
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            if not update_contact(db_path, contact_id, cleaned):
                self._redirect(
                    "/admin/contacts?error=contact_not_found"
                )
                return
            self._redirect(
                f"/admin/contacts/{contact_id}?ok=contact_updated"
            )
            return

        if path == "/admin/announcements":
            title = form.get("title", "").strip() or "Объявление"
            text = form.get("body", "").strip()
            raw_amount = form.get("ttl_amount", "").strip()
            unit = form.get("ttl_unit", "hours").strip()
            try:
                amount = int(raw_amount)
            except ValueError:
                amount = 0
            limit = MAX_TTL_HOURS if unit == "hours" else MAX_TTL_DAYS
            if (
                not text
                or len(title) > MAX_ANNOUNCEMENT_TITLE
                or len(text) > MAX_ANNOUNCEMENT_BODY
                or unit not in {"hours", "days"}
                or not (1 <= amount <= limit)
            ):
                if unit not in {"hours", "days"} or not (1 <= amount <= limit):
                    self._redirect("/admin/announcements?error=ttl_invalid")
                else:
                    self._redirect(
                        "/admin/announcements?error=announcement_fields"
                    )
                return
            now = datetime.now(timezone.utc)
            if unit == "hours":
                expires = now + timedelta(hours=amount)
            else:
                expires = now + timedelta(days=amount)
            create_announcement(
                db_path,
                title,
                text,
                expires.isoformat(timespec="seconds"),
            )
            self._redirect("/admin/announcements?ok=announcement_added")
            return

        if path == "/admin/profile":
            if user is None:
                self._redirect("/login")
                return
            if not user.get("is_admin"):
                self._send_html(
                    pages.forbidden_page(user), status=HTTPStatus.FORBIDDEN
                )
                return
            current_password = form.get("current_password", "")
            new_password = form.get("new_password", "")
            email = form.get("receipts_email", "").strip()
            admin_row = get_user_by_login_key(db_path, ADMIN_LOGIN)
            admin_hash = next(
                (row["password_hash"] for row in admin_row if row["is_admin"]),
                "",
            )
            if not verify_password(current_password, str(admin_hash)):
                self._redirect("/admin/profile?error=profile_wrong_password")
                return
            email_error = None
            if email:
                _clean, email_error = validate_email(email)
            if email_error or (
                new_password
                and not (
                    MIN_PASSWORD_LENGTH
                    <= len(new_password)
                    <= MAX_PASSWORD_LENGTH
                )
            ):
                self._redirect("/admin/profile?error=profile_fields")
                return
            update_admin_profile(
                db_path,
                new_password=new_password or None,
                receipts_email=email,
            )
            self._redirect("/admin/profile?ok=profile_updated")
            return

        mailing_match = re.fullmatch(r"/admin/mailings/(\d+)/delete", path)
        if mailing_match:
            removed = delete_mailing_recipient(
                db_path, int(mailing_match.group(1))
            )
            flag = (
                "ok=mailing_deleted"
                if removed
                else "error=mailing_not_found"
            )
            self._redirect(f"/admin/mailings?{flag}")
            return

        user_match = re.fullmatch(r"/admin/users/(\d+)/delete", path)
        if user_match:
            removed = delete_user(db_path, int(user_match.group(1)))
            flag = "ok=user_deleted" if removed else "error=user_not_found"
            self._redirect(f"/admin/users?{flag}")
            return

        announcement_match = re.fullmatch(
            r"/admin/announcements/(\d+)/delete", path
        )
        if announcement_match:
            removed = delete_announcement(
                db_path, int(announcement_match.group(1))
            )
            flag = (
                "ok=announcement_deleted"
                if removed
                else "error=announcement_not_found"
            )
            self._redirect(f"/admin/announcements?{flag}")
            return

        self._send_json(
            {"error": "Страница не найдена."}, status=HTTPStatus.NOT_FOUND
        )

    def _read_request_body(self) -> bytes | None:
        """Прочитать тело POST; вернуть None, если ответ уже отправлен."""
        content_length = self.headers.get("Content-Length")
        if content_length is None:
            self.close_connection = True
            self._send_json(
                {"message": "В запросе отсутствует тело."},
                status=HTTPStatus.LENGTH_REQUIRED,
            )
            return None

        try:
            length = int(content_length)
        except ValueError:
            self.close_connection = True
            self._send_json(
                {"message": "Некорректная длина запроса."},
                status=HTTPStatus.BAD_REQUEST,
            )
            return None

        if length < 0:
            self.close_connection = True
            self._send_json(
                {"message": "Некорректная длина запроса."},
                status=HTTPStatus.BAD_REQUEST,
            )
            return None

        if length > MAX_BODY_BYTES:
            self.close_connection = True
            self._send_json(
                {"message": "Слишком большой запрос."},
                status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
            return None

        return self.rfile.read(length)

    def log_message(self, format: str, *args: object) -> None:
        """Короткий лог в консоль без лишнего шума."""
        if urlsplit(getattr(self, "path", "")).path == "/api/health":
            return
        timestamp = datetime.now().strftime("%H:%M:%S")
        sys.stderr.write(f"[{timestamp}] {format % args}\n")


class AppServer(ThreadingHTTPServer):
    """HTTP-сервер с базой данных и классификатором."""

    daemon_threads = True
    # На Windows SO_REUSEADDR позволяет нескольким серверам занять один порт.
    # Это уже приводило к тому, что браузер попадал на старую версию.
    allow_reuse_address = os.name != "nt"

    def __init__(
        self,
        server_address: tuple[str, int],
        db_path: str | Path,
        classifier=None,
        demo_mode: bool = False,
    ) -> None:
        self.db_path = Path(db_path)
        self.classifier = classifier
        self.demo_mode = demo_mode
        super().__init__(server_address, RequestHandler)

    def server_bind(self) -> None:
        """На Windows занять порт монопольно и не пускать второй сервер."""
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(
                socket.SOL_SOCKET,
                socket.SO_EXCLUSIVEADDRUSE,
                1,
            )
        super().server_bind()

    def handle_error(self, request, client_address) -> None:
        """Не засорять консоль, когда браузер закрывает соединение."""
        error = sys.exc_info()[1]
        if isinstance(
            error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)
        ):
            return
        super().handle_error(request, client_address)


def make_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str | Path = DEFAULT_DB_PATH,
    classifier=None,
    demo_mode: bool = False,
) -> AppServer:
    """Создать сервер и подготовить базу данных."""
    init_db(db_path)
    sync_account_map(db_path)
    return AppServer((host, port), db_path, classifier, demo_mode)


def is_port_unavailable(error: OSError) -> bool:
    """Понять, что порт занят или зарезервирован Windows."""
    return (
        error.errno in (errno.EADDRINUSE, errno.EACCES)
        or getattr(error, "winerror", None) in (10013, 10048)
    )


def start_server(
    host: str,
    port: int,
    db_path: str | Path,
    fallback_attempts: int = PORT_FALLBACK_ATTEMPTS,
    classifier=None,
    demo_mode: bool = False,
) -> AppServer:
    """Запустить сервер; при занятом порте попробовать следующие."""
    if port == 0:
        return make_server(host, 0, db_path, classifier, demo_mode)

    last_error: OSError | None = None
    for candidate in range(port, port + fallback_attempts):
        try:
            return make_server(
                host, candidate, db_path, classifier, demo_mode
            )
        except OSError as error:
            if not is_port_unavailable(error):
                raise
            last_error = error
            if candidate + 1 < port + fallback_attempts:
                print(
                    f"Порт {candidate} недоступен, пробую {candidate + 1}…",
                    flush=True,
                )

    if last_error is not None:
        raise last_error
    raise OSError("Не удалось подобрать свободный порт")


def open_browser(url: str) -> None:
    """Открыть страницу, не роняя сервер при ошибке браузера."""
    try:
        opened = webbrowser.open(url)
    except Exception:
        opened = False
    if not opened:
        print(
            f"Не удалось автоматически открыть браузер. "
            f"Откройте вручную: {url}",
            file=sys.stderr,
            flush=True,
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Локальный сервис заявок для ТСЖ."
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("TSZH_HOST", "127.0.0.1"),
        help="Адрес сервера (по умолчанию 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("TSZH_PORT", "8000")),
        help="Порт сервера (по умолчанию 8000)",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Путь к файлу SQLite",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Открыть страницу сервиса в браузере после запуска",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Демо-режим: без запросов к DeepSeek и без платных вызовов",
    )
    parser.add_argument(
        "--demo-scenario",
        choices=DEMO_SCENARIOS,
        default="ok",
        help="Сценарий демо-режима (по умолчанию ok)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_env_file(BASE_DIR / ".env")
    args = parse_args(argv)

    if args.db:
        db_path = Path(args.db)
    elif args.demo:
        db_path = DEFAULT_DEMO_DB_PATH
    else:
        db_path = Path(os.environ.get("TSZH_DB_PATH", str(DEFAULT_DB_PATH)))

    try:
        classifier = build_classifier(
            demo=args.demo,
            demo_scenario=args.demo_scenario,
        )
    except (ValueError, TypeError) as error:
        print(f"Ошибка настройки классификатора: {error}", file=sys.stderr)
        return 1

    try:
        validate_static_files()
        server = start_server(
            args.host,
            args.port,
            db_path,
            classifier=classifier,
            demo_mode=args.demo,
        )
    except RuntimeError as error:
        print(f"Ошибка запуска: {error}", file=sys.stderr)
        return 1
    except sqlite3.Error as error:
        print(f"Не удалось открыть базу данных: {error}", file=sys.stderr)
        print(
            "Проверьте, что папка проекта доступна для записи, "
            "и запустите start.bat ещё раз.",
            file=sys.stderr,
        )
        return 1
    except OSError as error:
        print(f"Не удалось запустить сервер: {error}", file=sys.stderr)
        print(
            f"Проверьте, что порт {args.port} свободен, или запустите: "
            f"python app.py --port {args.port + 1}",
            file=sys.stderr,
        )
        return 1

    host, port = server.server_address[:2]
    display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{display_host}:{port}"
    resolved_db = Path(db_path).resolve()

    if getattr(classifier, "is_demo", False):
        classifier_status = (
            f"демо-сценарий '{args.demo_scenario}', внешних запросов нет"
        )
    else:
        classifier_status = (
            "отключена: заявки сохраняются и ждут обработки в админ-панели"
        )

    print()
    print("Сервис заявок ТСЖ запущен.")
    print(f"Откройте в браузере: {url}")
    print(f"База данных: {resolved_db}")
    print(f"ИИ-классификация: {classifier_status}")
    print("Остановить сервер: Ctrl+C")
    print(flush=True)

    if args.open:
        threading.Timer(0.6, open_browser, args=(url,)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер остановлен. Данные сохранены в SQLite.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
