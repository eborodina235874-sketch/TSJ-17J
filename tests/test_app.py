from __future__ import annotations

import io
import json
import os
import shutil
import socket
import sqlite3
import sys
import threading
import unittest
import urllib.error
import uuid
from contextlib import contextmanager
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import classifier  # noqa: E402

TEST_ADMIN_PASSWORD = "test-admin-password"
TEST_ADMIN_PASSWORD_NEW = "test-admin-password-new"
os.environ["TSZH_ADMIN_PASSWORD"] = TEST_ADMIN_PASSWORD

TEST_TMP_ROOT = ROOT / ".test-tmp"
TEST_TMP_ROOT.mkdir(exist_ok=True)


@contextmanager
def temporary_work_dir(prefix: str):
    path = TEST_TMP_ROOT / f"{prefix}-{uuid.uuid4().hex}"
    path.mkdir()
    try:
        yield str(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)


def unique_test_db(prefix: str) -> Path:
    """Отдельная база для каждого теста, без вложенных папок."""
    return TEST_TMP_ROOT / f"{prefix}-{uuid.uuid4().hex}.db"


def remove_test_db(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(f"{db_path}{suffix}").unlink(missing_ok=True)
        except OSError:
            pass


def make_account_map_xlsx(pairs: list[tuple[str, str]]) -> Path:
    """Собрать простейший xlsx «квартира — лицевой счёт» для тестов."""
    import zipfile

    rows = ["<row><c r='A1' t='inlineStr'><is><t>№ кв.</t></is></c>"
            "<c r='B1' t='inlineStr'><is><t>лиц.счет</t></is></c></row>"]
    for index, (apartment, account) in enumerate(pairs, start=2):
        rows.append(
            f"<row><c r='A{index}'><v>{apartment}</v></c>"
            f"<c r='B{index}'><v>{account}</v></c></row>"
        )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(rows)}</sheetData></worksheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Лист1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    path = TEST_TMP_ROOT / f"account-map-{uuid.uuid4().hex}.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", rels)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    return path


def make_payment_register_xlsx(
    path: Path,
    period_title: str,
    rows: list[tuple[str, datetime, float, float, str]],
) -> None:
    """Собрать минимальный реестр платежей в формате Insoft для теста."""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = f"Реестр платежей за {period_title}"
    headers = {
        "A": "№ кв.",
        "B": "№ лс",
        "C": "Месяц",
        "D": "Дата оплаты",
        "F": "Сод.ж и КУ",
        "H": "Кап.ремонт",
        "I": "Итого",
        "J": "Группа оплат",
    }
    for column, value in headers.items():
        sheet[f"{column}2"] = value
    for row_index, (account, paid_at, utilities, capital, bank) in enumerate(
        rows, start=3
    ):
        sheet.cell(row_index, 1, row_index - 2)
        sheet.cell(row_index, 2, account)
        sheet.cell(row_index, 4, paid_at)
        sheet.cell(row_index, 6, utilities)
        sheet.cell(row_index, 8, capital)
        sheet.cell(row_index, 9, utilities + capital)
        sheet.cell(row_index, 10, bank)
    workbook.save(path)


def valid_model_json(
    category: str = "Новый заказ",
    summary: str = "Нужно выполнить новую работу",
    manual: bool = False,
) -> str:
    return json.dumps(
        {
            "category": category,
            "summary": summary,
            "requires_manual_review": manual,
        },
        ensure_ascii=False,
    )


class FakeClassifier:
    """Классификатор для тестов без сети."""

    configured = True
    is_demo = False
    model = "fake"

    def __init__(self, content: str | None = None, error: str | None = None) -> None:
        self.content = content or valid_model_json()
        self.error = error
        self.calls = 0

    def classify(self, specialist: str, purpose: str) -> str:
        self.calls += 1
        if self.error:
            raise classifier.ClassifierError(self.error)
        return self.content


class ClassifierParsingTests(unittest.TestCase):
    def test_valid_categories_are_accepted(self) -> None:
        for category in classifier.MODEL_CATEGORIES:
            with self.subTest(category=category):
                parsed = classifier.parse_classification(
                    valid_model_json(category, "Краткое описание")
                )
                self.assertEqual(parsed["category"], category)
                self.assertEqual(parsed["summary"], "Краткое описание")
                self.assertIs(parsed["requires_manual_review"], False)

    def test_empty_content_is_rejected(self) -> None:
        with self.assertRaises(classifier.ClassifierError) as context:
            classifier.parse_classification("   \n  ")
        self.assertEqual(context.exception.code, "empty_response")

    def test_invalid_json_is_rejected(self) -> None:
        with self.assertRaises(classifier.ClassifierError) as context:
            classifier.parse_classification("not a json")
        self.assertEqual(context.exception.code, "invalid_json")

    def test_unknown_category_is_rejected(self) -> None:
        with self.assertRaises(classifier.ClassifierError) as context:
            classifier.parse_classification(
                valid_model_json("Неизвестная категория")
            )
        self.assertEqual(context.exception.code, "unknown_category")

    def test_other_category_always_requires_manual_review(self) -> None:
        parsed = classifier.parse_classification(
            valid_model_json("Другое", "Смешанное обращение", manual=False)
        )
        self.assertEqual(parsed["category"], "Другое")
        self.assertIs(parsed["requires_manual_review"], True)

    def test_empty_summary_is_rejected(self) -> None:
        content = json.dumps(
            {
                "category": "Новый заказ",
                "summary": "   ",
                "requires_manual_review": False,
            },
            ensure_ascii=False,
        )
        with self.assertRaises(classifier.ClassifierError) as context:
            classifier.parse_classification(content)
        self.assertEqual(context.exception.code, "empty_summary")

    def test_non_boolean_manual_review_is_rejected(self) -> None:
        content = json.dumps(
            {
                "category": "Новый заказ",
                "summary": "Описание",
                "requires_manual_review": "false",
            },
            ensure_ascii=False,
        )
        with self.assertRaises(classifier.ClassifierError) as context:
            classifier.parse_classification(content)
        self.assertEqual(context.exception.code, "invalid_manual_review")


class DeepSeekClientTests(unittest.TestCase):
    class Response:
        def __init__(self, content: str) -> None:
            self.content = content

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def read(self, _size: int = -1) -> bytes:
            return self.content.encode("utf-8")

    @mock.patch("classifier.urllib.request.urlopen")
    def test_client_uses_official_json_mode_settings(self, urlopen) -> None:
        envelope = {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": valid_model_json(
                            "Текущий заказ", "Уточнение по заказу"
                        )
                    },
                }
            ]
        }
        urlopen.return_value = self.Response(
            json.dumps(envelope, ensure_ascii=False)
        )
        api = classifier.DeepSeekClassifier(
            "test-secret-key", model="deepseek-flash", timeout=7
        )

        content = api.classify("электрик", "Когда придут по заявке?")
        parsed = classifier.parse_classification(content)

        self.assertEqual(parsed["category"], "Текущий заказ")
        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url, "https://api.deepseek.com/chat/completions"
        )
        self.assertEqual(
            request.get_header("Authorization"), "Bearer test-secret-key"
        )
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["model"], "deepseek-flash")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertFalse(body["stream"])
        self.assertGreaterEqual(body["max_tokens"], 1)
        self.assertLessEqual(body["max_tokens"], 300)
        self.assertIn("json", body["messages"][0]["content"].lower())
        self.assertIn("тема", body["messages"][1]["content"].lower())
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 7)

    @mock.patch("classifier.urllib.request.urlopen")
    def test_whitespace_content_from_json_mode_is_rejected(self, urlopen) -> None:
        envelope = {
            "choices": [
                {"finish_reason": "stop", "message": {"content": "   "}}
            ]
        }
        urlopen.return_value = self.Response(
            json.dumps(envelope, ensure_ascii=False)
        )
        api = classifier.DeepSeekClassifier("test-secret-key")

        with self.assertRaises(classifier.ClassifierError) as context:
            api.classify("слесарь", "Заменить кран")

        self.assertEqual(context.exception.code, "empty_response")

    @mock.patch("classifier.urllib.request.urlopen")
    def test_http_error_does_not_expose_key(self, urlopen) -> None:
        urlopen.side_effect = urllib.error.HTTPError(
            "https://api.deepseek.com/chat/completions",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b""),
        )
        api = classifier.DeepSeekClassifier("very-secret-key")

        with self.assertRaises(classifier.ClassifierError) as context:
            api.classify("слесарь", "Заменить кран")

        self.assertEqual(context.exception.code, "api_http_401")
        self.assertNotIn("very-secret-key", str(context.exception))

    def test_build_classifier_without_key_is_unconfigured(self) -> None:
        self.assertIsNone(classifier.build_classifier(env={}))

    def test_build_classifier_uses_documented_defaults(self) -> None:
        api = classifier.build_classifier(env={"DEEPSEEK_API_KEY": "key"})
        self.assertIsInstance(api, classifier.DeepSeekClassifier)
        self.assertEqual(api.model, "deepseek-flash")

    def test_demo_classifier_never_uses_network(self) -> None:
        demo = classifier.build_classifier(
            demo=True, demo_scenario="invalid-json"
        )
        self.assertIsInstance(demo, classifier.DemoClassifier)
        content = demo.classify("слесарь", "Заменить кран")
        with self.assertRaises(classifier.ClassifierError) as context:
            classifier.parse_classification(content)
        self.assertEqual(context.exception.code, "invalid_json")

    def test_env_file_loads_key_without_overriding_existing_values(self) -> None:
        env_path = unique_test_db("env").with_suffix(".env")
        env_path.write_text(
            "DEEPSEEK_API_KEY=from-file\nDEEPSEEK_MODEL=deepseek-flash\n",
            encoding="utf-8",
        )
        try:
            with mock.patch.dict(
                os.environ,
                {"DEEPSEEK_API_KEY": "already-set"},
                clear=True,
            ):
                classifier.load_env_file(env_path)
                self.assertEqual(os.environ["DEEPSEEK_API_KEY"], "already-set")
                self.assertEqual(os.environ["DEEPSEEK_MODEL"], "deepseek-flash")
        finally:
            env_path.unlink(missing_ok=True)


class ValidationTests(unittest.TestCase):
    def test_valid_request_is_normalized(self) -> None:
        cleaned, errors = app.validate_request(
            {
                "apartment": " 12 А ",
                "specialist": "Слесарь",
                "purpose": "  Заменить кран  ",
            }
        )

        self.assertEqual(errors, {})
        self.assertEqual(cleaned["apartment"], "12а")
        self.assertEqual(cleaned["specialist"], "слесарь")
        self.assertEqual(cleaned["purpose"], "Заменить кран")

    def test_empty_request_has_errors_for_all_fields(self) -> None:
        cleaned, errors = app.validate_request({})

        self.assertEqual(cleaned["apartment"], "")
        self.assertEqual(cleaned["specialist"], "")
        self.assertEqual(cleaned["purpose"], "")
        self.assertIn("apartment", errors)
        self.assertIn("specialist", errors)
        self.assertIn("purpose", errors)

    def test_whitespace_only_request_is_rejected(self) -> None:
        _cleaned, errors = app.validate_request(
            {"apartment": "   ", "specialist": "   ", "purpose": "   "}
        )
        self.assertIn("apartment", errors)
        self.assertIn("specialist", errors)
        self.assertIn("purpose", errors)

    def test_unknown_specialist_is_rejected(self) -> None:
        _cleaned, errors = app.validate_request(
            {
                "apartment": "12",
                "specialist": "дворник",
                "purpose": "Убрать листья",
            }
        )
        self.assertIn("specialist", errors)

    def test_specialist_over_20_characters_is_rejected(self) -> None:
        _cleaned, errors = app.validate_request(
            {
                "apartment": "12",
                "specialist": "с" * 21,
                "purpose": "Текст",
            }
        )
        self.assertIn("specialist", errors)

    def test_purpose_over_80_characters_is_rejected(self) -> None:
        _cleaned, errors = app.validate_request(
            {"apartment": "12", "specialist": "слесарь", "purpose": "я" * 81}
        )
        self.assertIn("purpose", errors)

    def test_purpose_at_limit_is_accepted(self) -> None:
        _cleaned, errors = app.validate_request(
            {"apartment": "12", "specialist": "слесарь", "purpose": "я" * 80}
        )
        self.assertNotIn("purpose", errors)

    def test_apartment_formats_are_checked(self) -> None:
        cases = {
            "12": True,
            "12а": True,
            "12 А": True,
            "1234": True,
            "12345": False,
            "12-3": False,
            "12аб": False,
            "abc": False,
            "": False,
        }
        for apartment, is_valid in cases.items():
            with self.subTest(apartment=apartment):
                _cleaned, errors = app.validate_request(
                    {
                        "apartment": apartment,
                        "specialist": "слесарь",
                        "purpose": "Текст",
                    }
                )
                self.assertEqual(
                    "apartment" not in errors,
                    is_valid,
                    errors.get("apartment"),
                )

    def test_non_object_payload_is_rejected(self) -> None:
        _cleaned, errors = app.validate_request(["не объект"])
        self.assertIn("apartment", errors)
        self.assertIn("specialist", errors)
        self.assertIn("purpose", errors)


class MeterValidationTests(unittest.TestCase):
    def test_decimal_comma_is_accepted(self) -> None:
        cleaned, errors = app.validate_meter_reading(
            {"apartment": "12", "meter": "cold_water", "value": "123,456"}
        )
        self.assertEqual(errors, {})
        self.assertAlmostEqual(cleaned["value"], 123.456)

    def test_leading_zeroes_are_accepted(self) -> None:
        cleaned, errors = app.validate_meter_reading(
            {"apartment": "12", "meter": "electricity", "value": "00123"}
        )
        self.assertEqual(errors, {})
        self.assertAlmostEqual(cleaned["value"], 123.0)

    def test_number_value_is_accepted(self) -> None:
        cleaned, errors = app.validate_meter_reading(
            {"apartment": "12", "meter": "hot_water", "value": 42}
        )
        self.assertEqual(errors, {})
        self.assertAlmostEqual(cleaned["value"], 42.0)

    def test_bad_value_formats_are_rejected(self) -> None:
        for value in ("12.3456", "-5", "abc", "", "1e3", "123 456", True):
            with self.subTest(value=value):
                _cleaned, errors = app.validate_meter_reading(
                    {"apartment": "12", "meter": "cold_water", "value": value}
                )
                self.assertIn("value", errors)

    def test_unknown_meter_is_rejected(self) -> None:
        _cleaned, errors = app.validate_meter_reading(
            {"apartment": "12", "meter": "gas", "value": "10"}
        )
        self.assertIn("meter", errors)

    def test_bad_apartment_is_rejected(self) -> None:
        _cleaned, errors = app.validate_meter_reading(
            {"apartment": "12-3", "meter": "cold_water", "value": "10"}
        )
        self.assertIn("apartment", errors)


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db_path = unique_test_db("database")
        app.init_db(self.db_path)
        self.account_map_path = make_account_map_xlsx(
            [("73", "9000000001")]
        )
        app.sync_account_map(self.db_path, self.account_map_path)

    def tearDown(self) -> None:
        if self.account_map_path is not None:
            self.account_map_path.unlink(missing_ok=True)
        remove_test_db(self.db_path)

    def test_schema_contains_requests_and_meter_readings(self) -> None:
        connection = sqlite3.connect(self.db_path)
        try:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        finally:
            connection.close()

        self.assertIn("requests", tables)
        self.assertIn("meter_readings", tables)
        self.assertIn("classification_usage", tables)
        self.assertIn("account_map", tables)

    def test_real_account_map_file_is_loaded(self) -> None:
        """Настоящий файл кв-л.сч.xlsx читается целиком."""
        if not app.ACCOUNT_MAP_PATH.is_file():
            self.skipTest("файл кв-л.сч.xlsx отсутствует")
        entries = app.read_account_map(app.ACCOUNT_MAP_PATH)
        self.assertTrue(entries)
        self.assertTrue(all(entry["account"] for entry in entries))

        loaded = app.sync_account_map(self.db_path, app.ACCOUNT_MAP_PATH)
        self.assertEqual(loaded, len(entries))
        self.assertIsNone(app.account_apartment(self.db_path, "0000000000"))

    def test_users_migration_allows_multiple_residents_per_account(self) -> None:
        """Старая база с UNIQUE на login_key пересобирается без UNIQUE."""
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute("DROP TABLE users")
            connection.execute(
                """
                CREATE TABLE users (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    login             TEXT NOT NULL,
                    login_key         TEXT NOT NULL UNIQUE,
                    password_hash     TEXT NOT NULL,
                    apartment         TEXT,
                    receipts_email    TEXT,
                    receipts_consent  INTEGER NOT NULL DEFAULT 0,
                    is_admin          INTEGER NOT NULL DEFAULT 0,
                    created_at        TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                INSERT INTO users
                    (login, login_key, password_hash, created_at)
                VALUES ('9000000001', '9000000001', 'x', '2026-01-01T00:00:00Z')
                """
            )
            connection.commit()
        finally:
            connection.close()

        app.init_db(self.db_path)

        connection = sqlite3.connect(self.db_path)
        try:
            rows = connection.execute(
                "SELECT login_key FROM users ORDER BY id"
            ).fetchall()
            indexes = connection.execute("PRAGMA index_list(users)").fetchall()
        finally:
            connection.close()
        # Старый житель сохранён; admin создаётся init_db при каждом запуске.
        self.assertEqual([row[0] for row in rows], ["9000000001", "admin"])
        # Остаётся только явный индекс, автоиндексов UNIQUE больше нет.
        self.assertFalse(
            any(str(row[1]).startswith("sqlite_autoindex") for row in indexes)
        )

        # Второй житель на том же счёте создаётся без ошибок.
        user = app.create_user(
            self.db_path,
            {
                "login": "9000000001",
                "login_key": "9000000001",
                "password": "79081234567",
                "phone": "79081234567",
                "receipts_consent": False,
                "receipts_email": "",
            },
        )
        self.assertEqual(user["apartment"], "73")
        self.assertEqual(user["phone"], "79081234567")

    def test_old_meter_table_is_migrated_to_monthly_rows(self) -> None:
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute("DROP TABLE meter_submissions")
            connection.execute(
                """
                CREATE TABLE meter_submissions (
                    apartment    TEXT PRIMARY KEY,
                    electricity  REAL,
                    cold_water   REAL,
                    hot_water    REAL,
                    gas          REAL,
                    submitted_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                INSERT INTO meter_submissions
                    (apartment, electricity, submitted_at)
                VALUES ('77', 123.5, '2026-12-13T10:00:00Z')
                """
            )
            connection.commit()
        finally:
            connection.close()

        app.init_db(self.db_path)

        connection = sqlite3.connect(self.db_path)
        try:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(meter_submissions)"
                )
            }
            row = connection.execute(
                "SELECT apartment, period FROM meter_submissions"
            ).fetchone()
        finally:
            connection.close()

        self.assertIn("period", columns)
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "77")
        self.assertEqual(row[1], "2026-12")

    def test_message_email_uses_current_admin_email(self) -> None:
        sent: list = []

        class FakeSMTP:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def __enter__(self) -> "FakeSMTP":
                return self

            def __exit__(self, *args) -> None:
                pass

            def login(self, username: str, password: str) -> None:
                pass

            def send_message(self, message) -> None:
                sent.append(message)

        user = {"apartment": "15", "login": "9000000015", "phone": "+79000000015"}
        environment = {
            "TSZH_SMTP_HOST": "smtp.example.com",
            "TSZH_SMTP_PORT": "465",
            "TSZH_SMTP_SECURITY": "ssl",
            "TSZH_SMTP_USER": "user@example.com",
            "TSZH_SMTP_PASSWORD": "app-password",
            "TSZH_SMTP_FROM": "user@example.com",
        }
        with mock.patch.dict(os.environ, environment), mock.patch(
            "app.smtplib.SMTP_SSL", FakeSMTP
        ):
            app.update_admin_profile(
                self.db_path, receipts_email="first@example.ru"
            )
            error = app.send_admin_message_email(
                self.db_path, user, "Первое сообщение"
            )
            self.assertIsNone(error)
            self.assertEqual(sent[-1]["To"], "first@example.ru")

            app.update_admin_profile(
                self.db_path, receipts_email="second@example.ru"
            )
            error = app.send_admin_message_email(
                self.db_path, user, "Второе сообщение"
            )
            self.assertIsNone(error)
            self.assertEqual(sent[-1]["To"], "second@example.ru")
            self.assertIn("Второе сообщение", sent[-1].get_content())

    def test_create_request_assigns_number_status_and_apartment(self) -> None:
        request = app.create_request(
            self.db_path, "12а", "слесарь", "Заменить кран"
        )

        self.assertEqual(request["number"], 1)
        self.assertEqual(request["apartment"], "12а")
        self.assertEqual(request["status"], "Принята")
        self.assertEqual(request["classification_status"], "pending")
        self.assertTrue(str(request["created_at"]).endswith("Z"))

    def test_requests_survive_reopening_database(self) -> None:
        app.create_request(self.db_path, "12", "электрик", "Нет света")
        app.init_db(self.db_path)

        requests = app.list_requests(self.db_path)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["purpose"], "Нет света")

    def test_list_is_sorted_from_newest_to_oldest(self) -> None:
        app.create_request(self.db_path, "1", "слесарь", "Первая")
        app.create_request(self.db_path, "2", "слесарь", "Вторая")

        requests = app.list_requests(self.db_path)
        self.assertEqual([item["purpose"] for item in requests], ["Вторая", "Первая"])

    def test_serialized_request_has_apartment_and_pending_classification(self) -> None:
        request = app.create_request(
            self.db_path, "7", "бухгалтер", "Нужна справка"
        )
        payload = app.serialize_request(request)

        self.assertEqual(payload["apartment"], "7")
        self.assertEqual(payload["classification"]["status"], "pending")
        self.assertIsNone(payload["classification"]["category"])

    def test_meter_reading_is_created_then_updated_in_same_period(self) -> None:
        reading, created = app.save_meter_reading(
            self.db_path, "12", "cold_water", "2026-12", 100.5
        )
        self.assertTrue(created)
        self.assertEqual(reading["meter_label"], "Холодная вода")
        self.assertEqual(reading["period_label"], "декабрь 2026")
        self.assertAlmostEqual(reading["value"], 100.5)

        updated, created_again = app.save_meter_reading(
            self.db_path, "12", "cold_water", "2026-12", 110.25
        )
        self.assertFalse(created_again)
        self.assertAlmostEqual(updated["value"], 110.25)

        connection = sqlite3.connect(self.db_path)
        try:
            count = connection.execute(
                "SELECT COUNT(*) FROM meter_readings"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 1)

    def test_previous_meter_reading_is_returned_for_earlier_period(self) -> None:
        app.save_meter_reading(self.db_path, "12", "cold_water", "2026-10", 80)
        app.save_meter_reading(self.db_path, "12", "cold_water", "2026-09", 70)

        previous = app.get_previous_meter_reading(
            self.db_path, "12", "cold_water", "2026-12"
        )

        self.assertIsNotNone(previous)
        self.assertEqual(previous["period"], "2026-10")
        self.assertAlmostEqual(previous["value"], 80)

    def test_previous_meter_reading_ignores_current_period(self) -> None:
        app.save_meter_reading(self.db_path, "12", "cold_water", "2026-12", 80)

        previous = app.get_previous_meter_reading(
            self.db_path, "12", "cold_water", "2026-12"
        )

        self.assertIsNone(previous)

    def test_old_database_migration_adds_apartment_and_meter_table(self) -> None:
        old_db = unique_test_db("migration")
        try:
            connection = sqlite3.connect(old_db)
            try:
                connection.execute(
                    """
                    CREATE TABLE requests (
                        number INTEGER PRIMARY KEY AUTOINCREMENT,
                        specialist TEXT NOT NULL,
                        purpose TEXT NOT NULL,
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO requests
                        (specialist, purpose, status, created_at)
                    VALUES ('слесарь', 'Старая заявка',
                            'Ожидает классификации', '2026-12-08T15:09:23Z')
                    """
                )
                connection.commit()
            finally:
                connection.close()

            app.init_db(old_db)
            old = app.get_request(old_db, 1)

            self.assertIsNotNone(old)
            self.assertEqual(old["purpose"], "Старая заявка")
            self.assertEqual(old["apartment"], None)
            self.assertEqual(old["classification_status"], "pending")

            created = app.create_request(old_db, "3", "слесарь", "Новая")
            self.assertEqual(created["apartment"], "3")
        finally:
            remove_test_db(old_db)


class ClassificationDatabaseTests(unittest.TestCase):
    """Проверки ИИ-классификации, которая понадобится админ-панели."""

    def setUp(self) -> None:
        self.db_path = unique_test_db("classification")
        app.init_db(self.db_path)

    def tearDown(self) -> None:
        remove_test_db(self.db_path)

    def test_success_is_saved_in_same_request(self) -> None:
        request = app.create_request(
            self.db_path, "12", "слесарь", "Заменить кран"
        )
        updated = app.classify_request(
            self.db_path, int(request["number"]), FakeClassifier()
        )

        self.assertIsNotNone(updated)
        self.assertEqual(updated["number"], request["number"])
        self.assertEqual(updated["classification_status"], "ready")
        self.assertEqual(updated["category"], "Новый заказ")
        self.assertEqual(updated["status"], "Классифицирована")
        self.assertEqual(len(app.list_requests(self.db_path)), 1)

    def test_failed_model_increments_limit_and_can_be_retried(self) -> None:
        request = app.create_request(
            self.db_path, "12", "электрик", "Нет света"
        )
        number = int(request["number"])

        failed = app.classify_request(
            self.db_path,
            number,
            FakeClassifier(error="invalid_json"),
        )
        self.assertEqual(failed["classification_status"], "unavailable")
        self.assertEqual(failed["classification_error"], "invalid_json")
        usage = app.get_classification_usage(self.db_path)
        self.assertEqual(usage["used"], 1)

        retried = app.classify_request(
            self.db_path,
            number,
            FakeClassifier(),
        )
        self.assertEqual(retried["number"], number)
        self.assertEqual(retried["classification_status"], "ready")
        self.assertEqual(retried["category"], "Новый заказ")
        self.assertEqual(len(app.list_requests(self.db_path)), 1)
        self.assertEqual(app.get_classification_usage(self.db_path)["used"], 2)

    def test_daily_limit_five_including_failures(self) -> None:
        fake = FakeClassifier(error="api_network_error")
        last = None
        for index in range(6):
            request = app.create_request(
                self.db_path, str(index + 1), "слесарь", f"Заявка {index + 1}"
            )
            last = app.classify_request(
                self.db_path, int(request["number"]), fake
            )

        self.assertEqual(fake.calls, 5)
        self.assertEqual(last["classification_status"], "unavailable")
        self.assertEqual(last["classification_error"], "limit_reached")
        usage = app.get_classification_usage(self.db_path)
        self.assertEqual(usage["used"], 5)
        self.assertEqual(usage["remaining"], 0)
        self.assertEqual(len(app.list_requests(self.db_path)), 6)

    def test_without_key_request_is_saved_without_api_attempt(self) -> None:
        request = app.create_request(
            self.db_path, "12", "бухгалтер", "Нужна справка"
        )
        updated = app.classify_request(
            self.db_path, int(request["number"]), None
        )

        self.assertEqual(updated["classification_status"], "unavailable")
        self.assertEqual(updated["classification_error"], "not_configured")
        self.assertEqual(app.get_classification_usage(self.db_path)["used"], 0)


class ProjectFilesTests(unittest.TestCase):
    def test_launcher_uses_windows_line_endings(self) -> None:
        data = (ROOT / "start.bat").read_bytes()
        self.assertIn(b"\r\n", data)

    def test_launcher_runs_app_py(self) -> None:
        text = (ROOT / "start.bat").read_text(encoding="utf-8")
        self.assertIn("app.py", text)

    def test_static_files_are_present(self) -> None:
        for name in ("index.html", "styles.css", "app.js", "favicon.svg"):
            with self.subTest(name=name):
                self.assertTrue((ROOT / "static" / name).is_file())

    def test_public_journal_page_is_removed(self) -> None:
        self.assertFalse((ROOT / "static" / "requests.html").exists())
        self.assertFalse((ROOT / "static" / "requests.js").exists())
        self.assertNotIn("/requests", app.STATIC_ROUTES)

    def test_env_example_contains_no_real_key(self) -> None:
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("DEEPSEEK_API_KEY="):
                self.assertEqual(line, "DEEPSEEK_API_KEY=")

    def test_local_env_is_ignored_by_git(self) -> None:
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".env", text.splitlines())


class ServerStartupTests(unittest.TestCase):
    def test_start_server_moves_to_next_port_when_busy(self) -> None:
        listener = socket.socket()
        db_path = unique_test_db("startup")
        server = None
        try:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            busy_port = listener.getsockname()[1]

            server = app.start_server(
                "127.0.0.1", busy_port, db_path, fallback_attempts=100
            )

            self.assertNotEqual(server.server_address[1], busy_port)
        finally:
            if server is not None:
                server.server_close()
            listener.close()
            remove_test_db(db_path)

    def test_two_servers_cannot_occupy_same_port(self) -> None:
        first_db = unique_test_db("bind-first")
        second_db = unique_test_db("bind-second")
        first = app.make_server("127.0.0.1", 0, first_db)
        port = first.server_address[1]
        second = None
        try:
            with self.assertRaises(OSError):
                second = app.make_server("127.0.0.1", port, second_db)
        finally:
            if second is not None:
                second.server_close()
            first.server_close()
            remove_test_db(first_db)
            remove_test_db(second_db)


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.db_path = unique_test_db("http")
        cls.account_map = make_account_map_xlsx(
            [(str(n), f"9000{n:06d}") for n in range(1, 26)]
        )
        os.environ["TSZH_ACCOUNT_MAP"] = str(cls.account_map)
        cls.server = app.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        remove_test_db(cls.db_path)
        del os.environ["TSZH_ACCOUNT_MAP"]
        try:
            cls.account_map.unlink()
        except OSError:
            pass

    def request(
        self,
        method: str,
        path: str,
        payload: object | None = None,
        raw_body: bytes | None = None,
        cookie: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        headers = {"Accept": "application/json"}
        body = None
        if raw_body is not None:
            body = raw_body
            headers["Content-Type"] = "application/json"
        elif payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if cookie:
            headers["Cookie"] = cookie

        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            response_body = response.read()
            response_headers = {k.lower(): v for k, v in response.getheaders()}
            return response.status, response_headers, response_body
        finally:
            connection.close()

    def form_request(
        self,
        method: str,
        path: str,
        form: dict[str, str] | None = None,
        cookie: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        body = urlencode(form or {}).encode("utf-8")
        headers = {
            "Accept": "text/html",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        if cookie:
            headers["Cookie"] = cookie
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            response_body = response.read()
            response_headers = {k.lower(): v for k, v in response.getheaders()}
            return response.status, response_headers, response_body
        finally:
            connection.close()

    @staticmethod
    def session_cookie(headers: dict[str, str]) -> str:
        return headers.get("set-cookie", "").split(";", 1)[0]

    @staticmethod
    def unique_phone() -> str:
        return f"8-900-{uuid.uuid4().int % 10**7:07d}"

    @staticmethod
    def unique_account() -> str:
        """Лицевой счёт из тестовой таблицы соответствий."""
        return f"9000{uuid.uuid4().int % 25 + 1:06d}"

    def login_cookie(self, login: str, password: str) -> str:
        status, headers, _body = self.form_request(
            "POST", "/login", {"login": login, "password": password}
        )
        self.assertEqual(status, 303)
        cookie = self.session_cookie(headers)
        self.assertTrue(cookie.startswith("tsj_session="))
        return cookie

    def json_body(self, body: bytes) -> dict:
        return json.loads(body.decode("utf-8"))

    def test_page_contains_main_sections(self) -> None:
        status, headers, body = self.request("GET", "/")
        page = body.decode("utf-8")

        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("ТСЖ «Волочаевская 17ж»", page)
        self.assertIn("Контакты", page)
        self.assertIn("Иванов Иван Иванович", page)
        self.assertIn("8-900-000-00-01", page)
        self.assertIn('class="meter-table"', page)
        self.assertIn("Показания принимаются до 20-го числа каждого месяца.", page)
        self.assertIn('<span class="button-label">Передать</span>', page)
        self.assertNotIn("Сообщения", page)
        self.assertIn('id="obyavleniya" hidden', page)
        self.assertNotIn("Актуальных объявлений нет.", page)
        self.assertNotIn("Вызвать специалиста", page)
        self.assertIn('href="/static/styles.css"', page)
        self.assertIn('src="/static/app.js"', page)
        self.assertIn('id="pokazaniya"', page)
        self.assertNotIn('class="mobile-bar"', page)
        self.assertNotIn("<footer", page)
        self.assertNotIn("Омск, ул. Волочаевская, 17ж", page)

    def test_journal_page_is_gone(self) -> None:
        for path in ("/requests", "/requests/", "/requests.html"):
            with self.subTest(path=path):
                status, _headers, _body = self.request("GET", path)
                self.assertEqual(status, 404)

    def test_requests_list_endpoint_is_closed(self) -> None:
        status, _headers, _body = self.request("GET", "/api/requests")
        self.assertEqual(status, 404)

    def test_static_files_are_served(self) -> None:
        for path, content_type in (
            ("/static/styles.css", "text/css"),
            ("/static/app.js", "text/javascript"),
            ("/static/auth.js", "text/javascript"),
            ("/static/cabinet.js", "text/javascript"),
            ("/static/admin-download.js", "text/javascript"),
            ("/static/admin-contacts.js", "text/javascript"),
            ("/static/receipt-viewer.js", "text/javascript"),
            ("/static/pdf.min.js", "text/javascript"),
            ("/static/pdf.worker.min.js", "text/javascript"),
            ("/static/favicon.svg", "image/svg+xml"),
            ("/static/favicon.ico", "image/x-icon"),
            ("/static/icons/icon-192.png", "image/png"),
            ("/static/icons/icon-512.png", "image/png"),
            ("/static/icons/apple-touch-icon.png", "image/png"),
        ):
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertIn(content_type, headers["content-type"])
                self.assertGreater(len(body), 100)

    def test_health_endpoint(self) -> None:
        status, headers, body = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers["content-type"])
        self.assertEqual(self.json_body(body), {"status": "ok"})

    def test_env_file_is_not_served(self) -> None:
        status, _headers, _body = self.request("GET", "/.env")
        self.assertEqual(status, 404)

    def test_response_has_security_headers(self) -> None:
        _status, headers, _body = self.request("GET", "/")
        self.assertIn("default-src 'self'", headers["content-security-policy"])
        self.assertEqual(headers["x-content-type-options"], "nosniff")

    def test_login_page_and_admin_login(self) -> None:
        status, _headers, page = self.request("GET", "/login")
        page_text = page.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("Вход", page_text)
        self.assertIn("Зарегистрироваться", page_text)

        status, _headers, body = self.form_request(
            "POST", "/login", {"login": "admin", "password": "wrong"}
        )
        self.assertEqual(status, 200)
        self.assertIn("Неверный лицевой счёт или телефон", body.decode("utf-8"))

        cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        status, _headers, page = self.request("GET", "/admin", cookie=cookie)
        page_text = page.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("Управление ТСЖ", page_text)
        self.assertIn('class="admin-menu-button"', page_text)
        for label in ("Объявления", "Показания", "Сообщения", "Загрузки", "Рассылки", "База данных", "Профиль"):
            self.assertIn(label, page_text)
        self.assertNotIn("Зарегистрированные жители", page_text)
        self.assertNotIn("Все сообщения", page_text)

    def test_resident_registration_and_login(self) -> None:
        account = "9000000001"
        phone = self.unique_phone()
        form = {
            "login": account,
            "phone": phone,
            "receipts_consent": "1",
            "receipts_email": "resident@example.ru",
        }
        status, headers, _body = self.form_request("POST", "/register", form)
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/cabinet")
        cookie = self.session_cookie(headers)
        self.assertTrue(cookie.startswith("tsj_session="))

        status, _headers, page = self.request("GET", "/cabinet", cookie=cookie)
        page_text = page.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn(account, page_text)
        self.assertIn("Личный кабинет. Квартира ", page_text)
        self.assertIn(f"Лицевой счет {account}", page_text)
        self.assertIn("Написать сообщение", page_text)
        self.assertIn('href="/cabinet/messages"', page_text)
        self.assertNotIn("account-footer", page_text)
        self.assertNotIn("Омск, ул. Волочаевская, 17ж", page_text)
        self.assertNotIn("resident@example.ru", page_text)
        self.assertNotIn("Квитанции", page_text)
        self.assertNotIn("Здравствуйте", page_text)
        self.assertNotIn("Мои сообщения", page_text)
        self.assertNotIn("Написать в правление", page_text)

        for path in ("/cabinet/messages", "/cabinet/receipts"):
            with self.subTest(path=path):
                status, _headers, page = self.request(
                    "GET", path, cookie=cookie
                )
                self.assertEqual(status, 200)
                subpage = page.decode("utf-8")
                self.assertIn(">Личный кабинет</a>", subpage)
                self.assertNotIn("Назад в кабинет", subpage)

        # Тот же счёт и тот же телефон — повторная регистрация отклоняется.
        status, _headers, body = self.form_request("POST", "/register", form)
        self.assertEqual(status, 400)
        self.assertIn("уже зарегистрирован", body.decode("utf-8"))

        # Второй житель на том же лицевом счёте — другой телефон.
        second_phone = self.unique_phone()
        second_form = {
            "login": account,
            "phone": second_phone,
        }
        status, headers, _body = self.form_request(
            "POST", "/register", second_form
        )
        self.assertEqual(status, 303)
        second_cookie = self.session_cookie(headers)

        status, _headers, _body = self.request(
            "GET", "/cabinet", cookie=second_cookie
        )
        self.assertEqual(status, 200)

        # Оба жителя входят по своему телефону.
        first_cookie = self.login_cookie(account, phone)
        status, _headers, page = self.request(
            "GET", "/cabinet", cookie=first_cookie
        )
        self.assertEqual(status, 200)
        self.assertIn(account, page.decode("utf-8"))

        # Неизвестный лицевой счёт отклоняется.
        unknown_form = {
            "login": "1234567890",
            "phone": self.unique_phone(),
        }
        status, _headers, body = self.form_request(
            "POST", "/register", unknown_form
        )
        self.assertEqual(status, 400)
        self.assertIn("не найден", body.decode("utf-8"))

    def test_admin_users_page_shows_residents(self) -> None:
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        account = "9000000002"
        phone = self.unique_phone()
        consent_phone = self.unique_phone()
        self.form_request(
            "POST",
            "/register",
            {
                "login": account,
                "phone": phone,
            },
        )
        self.form_request(
            "POST",
            "/register",
            {
                "login": account,
                "phone": consent_phone,
                "receipts_consent": "1",
                "receipts_email": "second@example.ru",
            },
        )

        status, _headers, page = self.request(
            "GET", "/admin/users", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        page_text = page.decode("utf-8")
        self.assertIn("База данных жителей", page_text)
        self.assertIn("№кв.", page_text)
        self.assertIn("лиц.счет", page_text)
        self.assertIn("email", page_text)
        self.assertIn(account, page_text)
        self.assertIn("second@example.ru", page_text)
        # Квартира определена из таблицы соответствий.
        self.assertIn(">2<", page_text)
        self.assertIn("✓", page_text)
        # Иконки действий в каждой строке и скрипт редактирования.
        self.assertIn('class="row-action row-edit"', page_text)
        self.assertIn('class="row-action row-delete"', page_text)
        self.assertIn("admin-users.js", page_text)

        # Простому жителю страница недоступна.
        resident_cookie = self.login_cookie(account, phone)
        status, _headers, _body = self.request(
            "GET", "/admin/users", cookie=resident_cookie
        )
        self.assertEqual(status, 403)

    def test_admin_can_edit_and_delete_resident_row(self) -> None:
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        account = "9000000003"
        phone = self.unique_phone()
        self.form_request(
            "POST", "/register", {"login": account, "phone": phone}
        )
        resident_cookie = self.login_cookie(account, phone)
        user_id = self._residents_now()

        # Изменение: счёт 9000000004 (кв. 4), новая почта и согласие.
        status, _headers, body = self.request(
            "POST",
            f"/api/admin/users/{user_id}",
            {
                "login": "9000000004",
                "phone": phone,
                "receipts_email": "edited@example.ru",
                "receipts_consent": "1",
            },
            cookie=admin_cookie,
        )
        self.assertEqual(status, 200)
        data = self.json_body(body)
        self.assertEqual(data["resident"]["apartment"], "4")
        self.assertEqual(data["resident"]["receipts_email"], "edited@example.ru")

        # После смены счёта старая сессия жителя остаётся валидной,
        # но данные обновлены.
        status, _headers, page = self.request(
            "GET", "/admin/users", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        page_text = page.decode("utf-8")
        self.assertIn("9000000004", page_text)
        self.assertIn("edited@example.ru", page_text)

        # Неверные значения отклоняются: счёт вне таблицы.
        status, _headers, body = self.request(
            "POST",
            f"/api/admin/users/{user_id}",
            {"login": "1111111111", "phone": phone},
            cookie=admin_cookie,
        )
        self.assertEqual(status, 400)
        self.assertIn("не найден", self.json_body(body)["errors"]["login"])

        # Телефон, занятый другим жителем того же счёта, отклоняется.
        other_phone = self.unique_phone()
        self.form_request(
            "POST", "/register", {"login": "9000000004", "phone": other_phone}
        )
        status, _headers, body = self.request(
            "POST",
            f"/api/admin/users/{user_id}",
            {"login": "9000000004", "phone": other_phone},
            cookie=admin_cookie,
        )
        self.assertEqual(status, 400)
        self.assertIn(
            "уже зарегистрирован", self.json_body(body)["errors"]["phone"]
        )

        # Несуществующий житель — 404, а не путаница ошибок.
        status, _headers, body = self.request(
            "POST",
            "/api/admin/users/99999",
            {"login": account, "phone": phone},
            cookie=admin_cookie,
        )
        self.assertEqual(status, 404)

        # Без прав — 401/403.
        status, _headers, _body = self.request(
            "POST",
            f"/api/admin/users/{user_id}",
            {"login": account, "phone": phone},
        )
        self.assertEqual(status, 401)
        other_cookie = self.login_cookie("9000000004", other_phone)
        status, _headers, _body = self.request(
            "POST",
            f"/api/admin/users/{user_id}",
            {"login": account, "phone": phone},
            cookie=other_cookie,
        )
        self.assertEqual(status, 403)

        # Удаление строки жителя.
        status, headers, _body = self.form_request(
            "POST", f"/admin/users/{user_id}/delete", cookie=admin_cookie
        )
        self.assertEqual(status, 303)
        self.assertIn("user_deleted", headers["location"])

        # Удалённого больше нет в списке.
        status, _headers, page = self.request(
            "GET", "/admin/users", cookie=admin_cookie
        )
        self.assertNotIn("edited@example.ru", page.decode("utf-8"))

        # Админа удалить нельзя.
        status, headers, _body = self.form_request(
            "POST", "/admin/users/1/delete", cookie=admin_cookie
        )
        self.assertEqual(status, 303)
        self.assertIn("user_not_found", headers["location"])

    def _residents_now(self) -> int:
        """id последнего зарегистрированного жителя."""
        status, _headers, body = self.request(
            "GET", "/admin/users", cookie=self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        )
        import re

        ids = re.findall(r'data-id="(\d+)"', body.decode("utf-8"))
        return int(ids[-1])

    def test_admin_profile_password_change(self) -> None:
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        new_password = TEST_ADMIN_PASSWORD_NEW

        status, headers, _body = self.form_request(
            "POST",
            "/admin/profile",
            {
                "current_password": TEST_ADMIN_PASSWORD,
                "new_password": new_password,
                "receipts_email": "admin@example.ru",
            },
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("profile_updated", headers["location"])

        # Вход со старым паролем отклоняется.
        status, _headers, _body = self.form_request(
            "POST", "/login", {"login": "admin", "password": TEST_ADMIN_PASSWORD}
        )
        self.assertEqual(status, 200)

        # Вход с новым паролем работает.
        new_cookie = self.login_cookie("admin", new_password)
        status, _headers, page = self.request(
            "GET", "/admin/profile", cookie=new_cookie
        )
        self.assertEqual(status, 200)
        page_text = page.decode("utf-8")
        self.assertIn("admin@example.ru", page_text)
        self.assertIn('name="current_password" type="text"', page_text)
        self.assertIn('name="new_password" type="text"', page_text)

        # Неверный текущий пароль — отказ.
        status, headers, _body = self.form_request(
            "POST",
            "/admin/profile",
            {
                "current_password": "wrong-password",
                "new_password": "9182736",
                "receipts_email": "",
            },
            cookie=new_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("profile_wrong_password", headers["location"])

        # Короткий новый пароль — отказ.
        status, headers, _body = self.form_request(
            "POST",
            "/admin/profile",
            {
                "current_password": new_password,
                "new_password": "123",
                "receipts_email": "",
            },
            cookie=new_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("profile_fields", headers["location"])

        # Жителю профиль недоступен.
        account = "9000000005"
        resident_cookie = self.login_cookie(account, self.registered_phone(account))
        status, _headers, _body = self.request(
            "GET", "/admin/profile", cookie=resident_cookie
        )
        self.assertEqual(status, 403)

        # Возврат исходного пароля, чтобы не задеть другие тесты.
        app.update_admin_profile(
            self.db_path, new_password=TEST_ADMIN_PASSWORD, receipts_email=""
        )

    def registered_phone(self, account: str) -> str:
        phone = self.unique_phone()
        self.form_request(
            "POST", "/register", {"login": account, "phone": phone}
        )
        return phone

    def test_admin_dashboard_has_only_seven_sections(self) -> None:
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        status, _headers, page = self.request(
            "GET", "/admin", cookie=admin_cookie
        )
        page_text = page.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("Объявления", page_text)
        self.assertIn("Показания", page_text)
        self.assertIn("Сообщения", page_text)
        self.assertIn("Загрузки", page_text)
        self.assertIn("База данных", page_text)
        self.assertIn("Профиль", page_text)
        self.assertIn("Контакты", page_text)
        self.assertNotIn("Зарегистрированные жители", page_text)
        self.assertNotIn("Все заявки", page_text)

        for path, label in (
            ("/admin/announcements", "Новое объявление"),
            ("/admin/messages", "Сообщения жителей"),
            ("/admin/downloads", "Выбрать папку"),
            ("/admin/users", "База данных жителей"),
            ("/admin/profile", "Профиль администратора"),
            ("/admin/contacts", "Добавить контакт"),
            ("/admin/archive", "Архив объявлений"),
            ("/admin/meter-readings", "Показания жителей"),
        ):
            with self.subTest(path=path):
                status, _headers, page = self.request(
                    "GET", path, cookie=admin_cookie
                )
                self.assertEqual(status, 200)
                page_text = page.decode("utf-8")
                self.assertIn(label, page_text)
                self.assertIn(">Админ-панель</a>", page_text)
                self.assertNotIn("Назад в админку", page_text)
                self.assertNotIn("Назад к объявлениям", page_text)
                if path == "/admin/downloads":
                    self.assertNotIn("Скачать Excel", page_text)

    def test_contacts_admin_crud_and_public_api(self) -> None:
        status, _headers, body = self.request("GET", "/api/contacts")
        self.assertEqual(status, 200)
        contacts = self.json_body(body)["contacts"]
        self.assertTrue(
            any(
                item["role"] == "Председатель ТСЖ"
                and item["phones"][0]["tel"] == "+79000000001"
                for item in contacts
            )
        )

        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        role = f"Тестовый контакт {uuid.uuid4().hex[:8]}"
        status, headers, _body = self.form_request(
            "POST",
            "/admin/contacts",
            {
                "role": role,
                "name": "Иван",
                "phones": "8-900-000-00-16\n8-900-000-00-02",
                "show_max": "1",
            },
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("contact_added", headers["location"])

        status, _headers, body = self.request("GET", "/api/contacts")
        contact = next(
            item for item in self.json_body(body)["contacts"] if item["role"] == role
        )
        contact_id = contact["id"]
        self.assertEqual(contact["name"], "Иван")
        self.assertEqual(
            [phone["tel"] for phone in contact["phones"]],
            ["+79000000016", "+79000000002"],
        )
        self.assertTrue(contact["show_max"])

        status, _headers, page = self.request(
            "GET", "/admin/contacts", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        self.assertIn(role, page.decode("utf-8"))

        status, _headers, page = self.request(
            "GET", f"/admin/contacts/{contact_id}", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        self.assertIn(role, page.decode("utf-8"))

        new_role = role + " обновлён"
        status, headers, _body = self.form_request(
            "POST",
            f"/admin/contacts/{contact_id}",
            {
                "role": new_role,
                "name": "Пётр",
                "phones": "8-900-000-00-13",
            },
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("contact_updated", headers["location"])

        status, _headers, body = self.request("GET", "/api/contacts")
        updated = next(
            item
            for item in self.json_body(body)["contacts"]
            if item["id"] == contact_id
        )
        self.assertEqual(updated["role"], new_role)
        self.assertEqual(updated["name"], "Пётр")
        self.assertEqual(updated["phones"][0]["tel"], "+79000000013")
        self.assertFalse(updated["show_max"])

        status, _headers, page = self.form_request(
            "POST",
            "/admin/contacts",
            {"role": "Неверный", "phones": "это не телефон"},
            cookie=admin_cookie,
        )
        self.assertEqual(status, 400)
        self.assertIn("Проверьте телефоны", page.decode("utf-8"))

        status, headers, _body = self.form_request(
            "POST",
            f"/admin/contacts/{contact_id}/delete",
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("contact_deleted", headers["location"])
        status, _headers, body = self.request("GET", "/api/contacts")
        self.assertFalse(
            any(
                item["id"] == contact_id
                for item in self.json_body(body)["contacts"]
            )
        )

    def test_receipts_upload_current_and_archive(self) -> None:
        account = self.unique_account()
        phone = self.unique_phone()
        _status, headers, _body = self.form_request(
            "POST", "/register", {"login": account, "phone": phone}
        )
        resident_cookie = self.session_cookie(headers)
        user = app.get_user_by_login_key(
            self.db_path, app.login_key(account)
        )[0]
        apartment = str(user["apartment"])
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)

        with temporary_work_dir("receipts") as temporary:
            incoming = Path(temporary) / "incoming"
            storage = Path(temporary) / "storage"
            incoming.mkdir()
            pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
            (incoming / f"01.26-{apartment}.pdf").write_bytes(pdf)
            (incoming / f"02.26-{apartment}.pdf").write_bytes(pdf)
            app.set_setting(self.db_path, "uploads_folder", str(incoming))
            app.set_setting(self.db_path, "receipts_folder", str(incoming))

            with mock.patch("app.RECEIPTS_DIR", storage), mock.patch(
                "app.send_receipt_emails",
                return_value={"sent": 0, "failed": 0, "errors": []},
            ):
                status, headers, _body = self.form_request(
                    "POST",
                    "/admin/downloads/upload",
                    cookie=admin_cookie,
                )
                self.assertEqual(status, 303)
                self.assertEqual(headers["location"], "/admin/downloads")

                status, _headers, page = self.request(
                    "GET", "/admin/downloads", cookie=admin_cookie
                )
                uploads_text = page.decode("utf-8")
                self.assertEqual(status, 200)
                self.assertIn("Архив загрузок", uploads_text)
                self.assertIn("Что загружаем", uploads_text)
                self.assertIn("Квитанция", uploads_text)
                self.assertIn("январь 2026", uploads_text)
                self.assertIn("февраль 2026", uploads_text)
                self.assertIn("Дата загрузки", uploads_text)

                receipts = app.list_resident_receipts(
                    self.db_path, apartment
                )
                self.assertEqual(len(receipts), 2)
                current = receipts[0]
                archive = receipts[1]
                self.assertEqual(current["period"], "2026-02")
                self.assertEqual(archive["period"], "2026-01")

                status, _headers, page = self.request(
                    "GET", "/cabinet", cookie=resident_cookie
                )
                page_text = page.decode("utf-8")
                self.assertEqual(status, 200)
                self.assertNotIn("cabinet-receipt-head", page_text)
                self.assertIn(
                    f'/cabinet/receipts/{current["id"]}/file', page_text
                )
                self.assertIn("receipt-print", page_text)
                self.assertIn("data-pdf-viewer", page_text)
                self.assertIn("receipt-viewer", page_text)
                self.assertIn("data-pay-toggle", page_text)
                self.assertIn(">Оплатить</button>", page_text)
                self.assertIn('id="pay-banks"', page_text)
                self.assertIn("Сбербанк", page_text)
                self.assertIn("Архив квитанций", page_text)
                self.assertIn('href="/cabinet/payments"', page_text)
                self.assertIn("data-receipts-toggle", page_text)
                self.assertIn('id="receipts-menu"', page_text)
                self.assertIn("январь 2026", page_text)
                self.assertIn(
                    f'/cabinet?receipt={archive["id"]}', page_text
                )
                self.assertNotIn("cabinet-back-button", page_text)
                self.assertNotIn("Квитанция за январь 2026", page_text)

                status, _headers, page = self.request(
                    "GET",
                    f'/cabinet?receipt={archive["id"]}',
                    cookie=resident_cookie,
                )
                selected_text = page.decode("utf-8")
                self.assertEqual(status, 200)
                self.assertIn(
                    f'/cabinet/receipts/{archive["id"]}/file', selected_text
                )
                self.assertIn("cabinet-back-button", selected_text)
                self.assertIn('href="/cabinet"', selected_text)
                self.assertNotIn(
                    f'/cabinet/receipts/{current["id"]}/file', selected_text
                )

                status, _headers, page = self.request(
                    "GET", "/cabinet/pay", cookie=resident_cookie
                )
                pay_text = page.decode("utf-8")
                self.assertEqual(status, 200)
                self.assertIn("Оплата квитанции", pay_text)
                self.assertIn("Сбербанк", pay_text)
                self.assertIn("https://online.sberbank.ru/", pay_text)

                status, _headers, page = self.request(
                    "GET", "/cabinet/receipts", cookie=resident_cookie
                )
                archive_text = page.decode("utf-8")
                self.assertEqual(status, 200)
                self.assertIn("январь 2026", archive_text)
                self.assertIn("Открыть", archive_text)
                self.assertIn(
                    f'/cabinet?receipt={archive["id"]}', archive_text
                )
                self.assertNotIn("Квитанция за февраль 2026", archive_text)

                status, headers, body = self.request(
                    "GET",
                    f'/cabinet/receipts/{current["id"]}/file',
                    cookie=resident_cookie,
                )
                self.assertEqual(status, 200)
                self.assertIn("application/pdf", headers["content-type"])
                self.assertIn(
                    "frame-ancestors 'self'",
                    headers["content-security-policy"],
                )
                self.assertTrue(body.startswith(b"%PDF-"))
                status, _headers, body = self.request(
                    "GET",
                    f'/cabinet/receipts/{archive["id"]}/file',
                    cookie=resident_cookie,
                )
                self.assertEqual(status, 200)
                self.assertTrue(body.startswith(b"%PDF-"))

    def test_mailing_journal_manual_and_registered(self) -> None:
        account = self.unique_account()
        phone = self.unique_phone()
        registered_email = f"journal-{uuid.uuid4().hex[:8]}@example.ru"
        _status, _headers, _body = self.form_request(
            "POST",
            "/register",
            {
                "login": account,
                "phone": phone,
                "receipts_consent": "1",
                "receipts_email": registered_email,
            },
        )
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        manual_email = f"manual-{uuid.uuid4().hex[:8]}@example.ru"
        status, headers, _body = self.form_request(
            "POST",
            "/admin/mailings/add",
            {"apartment": "201", "email": manual_email},
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/admin/mailings?ok=mailing_added")

        status, _headers, page = self.request(
            "GET", "/admin/mailings", cookie=admin_cookie
        )
        page_text = page.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn("Журнал рассылок", page_text)
        self.assertIn(registered_email, page_text)
        self.assertIn(manual_email, page_text)
        self.assertIn("Добавить адрес вручную", page_text)

        status, _headers, page = self.form_request(
            "POST",
            "/admin/mailings/add",
            {"apartment": "201", "email": manual_email},
            cookie=admin_cookie,
        )
        self.assertEqual(status, 400)
        self.assertIn("Такой адрес уже есть в журнале.", page.decode("utf-8"))

        manual_entry = next(
            item
            for item in app.list_mailing_journal(self.db_path)
            if item["email"] == manual_email
        )
        status, headers, _body = self.form_request(
            "POST",
            f'/admin/mailings/{manual_entry["manual_id"]}/delete',
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/admin/mailings?ok=mailing_deleted")
        self.assertNotIn(
            manual_email,
            {
                item["email"]
                for item in app.list_mailing_journal(self.db_path)
            },
        )

    def test_receipt_upload_sends_email_from_journal(self) -> None:
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        recipient = f"receipt-{uuid.uuid4().hex[:8]}@example.ru"
        app.create_mailing_recipient(self.db_path, "999", recipient)
        sent: list = []

        class FakeSMTP:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def __enter__(self) -> "FakeSMTP":
                return self

            def __exit__(self, *args) -> None:
                pass

            def login(self, username: str, password: str) -> None:
                pass

            def send_message(self, message) -> None:
                sent.append(message)

        environment = {
            "TSZH_SMTP_HOST": "smtp.example.com",
            "TSZH_SMTP_PORT": "465",
            "TSZH_SMTP_SECURITY": "ssl",
            "TSZH_SMTP_USER": "user@example.com",
            "TSZH_SMTP_PASSWORD": "app-password",
            "TSZH_SMTP_FROM": "user@example.com",
        }
        with temporary_work_dir("receipt-mail") as temporary:
            incoming = Path(temporary) / "incoming"
            storage = Path(temporary) / "storage"
            incoming.mkdir()
            (incoming / "01.26-999.pdf").write_bytes(
                b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
            )
            app.set_setting(self.db_path, "uploads_folder", str(incoming))
            app.set_setting(self.db_path, "payments_file", "")
            with mock.patch("app.RECEIPTS_DIR", storage), mock.patch.dict(
                os.environ, environment
            ), mock.patch("app.smtplib.SMTP_SSL", FakeSMTP):
                status, headers, _body = self.form_request(
                    "POST",
                    "/admin/downloads/upload",
                    cookie=admin_cookie,
                )
            self.assertEqual(status, 303)
            self.assertEqual(headers["location"], "/admin/downloads")
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["To"], recipient)
            attachments = list(sent[0].iter_attachments())
            self.assertEqual(len(attachments), 1)
            self.assertEqual(attachments[0].get_filename(), "01.26-999.pdf")
            body = sent[0].get_body()
            self.assertIsNotNone(body)
            self.assertIn("квартире 999", body.get_content())

        entry = next(
            item
            for item in app.list_mailing_journal(self.db_path)
            if item["email"] == recipient
        )
        app.delete_mailing_recipient(self.db_path, int(entry["manual_id"]))

    def test_payment_file_upload_and_picker(self) -> None:
        account = self.unique_account()
        core = app.account_core(account)
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        with temporary_work_dir("payment-file") as temporary:
            folder = Path(temporary) / "incoming"
            folder.mkdir()
            payment_file = folder / "реестр оплат.xlsx"
            make_payment_register_xlsx(
                payment_file,
                "февраль 2026 года",
                [(core, datetime(2026, 2, 10), 50.0, 5.0, "Сбербанк")],
            )
            app.set_setting(self.db_path, "uploads_folder", str(folder))
            app.set_setting(self.db_path, "payments_file", "")

            with mock.patch(
                "app.choose_payment_file_dialog",
                return_value=str(payment_file),
            ):
                status, headers, _body = self.request(
                    "GET",
                    "/admin/downloads/select-payment-file",
                    cookie=admin_cookie,
                )
            self.assertEqual(status, 303)
            self.assertEqual(headers["location"], "/admin/downloads")
            self.assertEqual(
                app.get_setting(self.db_path, "payments_file"),
                str(payment_file),
            )

            status, _headers, page = self.request(
                "GET", "/admin/downloads", cookie=admin_cookie
            )
            page_text = page.decode("utf-8")
            self.assertEqual(status, 200)
            self.assertIn("Выбрать файл", page_text)
            self.assertIn("реестр оплат.xlsx", page_text)

            status, headers, _body = self.form_request(
                "POST",
                "/admin/downloads/upload",
                cookie=admin_cookie,
            )
            self.assertEqual(status, 303)
            self.assertEqual(headers["location"], "/admin/downloads")

            payments = app.list_resident_payments(self.db_path, account)
            self.assertEqual(
                {(item["category"], item["amount"]) for item in payments},
                {("utilities", 50.0), ("capital", 5.0)},
            )
            self.assertTrue(
                all(item["payment_date"] == "2026-02-10" for item in payments)
            )
            self.assertTrue(all(item["bank"] == "Сбербанк" for item in payments))
            app.set_setting(self.db_path, "payments_file", "")

    def test_payments_upload_and_cabinet_history(self) -> None:
        account = self.unique_account()
        phone = self.unique_phone()
        _status, headers, _body = self.form_request(
            "POST", "/register", {"login": account, "phone": phone}
        )
        resident_cookie = self.session_cookie(headers)
        user = app.get_user_by_login_key(
            self.db_path, app.login_key(account)
        )[0]
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        core = app.account_core(account)

        with temporary_work_dir("payments") as temporary:
            incoming = Path(temporary) / "incoming"
            incoming.mkdir()
            make_payment_register_xlsx(
                incoming / "реестр оплат.xlsx",
                "январь 2026 года",
                [(core, datetime(2026, 1, 15), 100.5, 20.25, "Банки")],
            )
            make_payment_register_xlsx(
                incoming / "реестр оплат 2025.xlsx",
                "декабрь 2025 года",
                [(core, datetime(2025, 12, 15), 999.0, 0.0, "Сбербанк")],
            )
            app.set_setting(self.db_path, "uploads_folder", str(incoming))

            with mock.patch(
                "app.choose_folder_dialog", return_value=str(incoming)
            ):
                status, headers, _body = self.request(
                    "GET",
                    "/admin/downloads/select-folder",
                    cookie=admin_cookie,
                )
            self.assertEqual(status, 303)
            self.assertEqual(headers["location"], "/admin/downloads")
            self.assertEqual(
                app.get_setting(self.db_path, "uploads_folder"),
                str(incoming),
            )

            status, headers, _body = self.form_request(
                "POST",
                "/admin/downloads/upload",
                cookie=admin_cookie,
            )
            self.assertEqual(status, 303)
            self.assertEqual(headers["location"], "/admin/downloads")

            status, _headers, page = self.request(
                "GET", "/admin/downloads", cookie=admin_cookie
            )
            uploads_text = page.decode("utf-8")
            self.assertEqual(status, 200)
            self.assertNotIn(
                "Платежи загружаются в приложение 1 раз в месяц 20-го числа.",
                uploads_text,
            )
            self.assertNotIn('type="file"', uploads_text)
            self.assertIn("Что загружаем", uploads_text)
            self.assertIn("Реестр платежей", uploads_text)
            self.assertIn("январь 2026", uploads_text)
            self.assertNotIn("декабрь 2025", uploads_text)
            self.assertEqual(
                uploads_text.count('href="/admin/downloads/select-folder"'), 1
            )
            self.assertNotIn("/admin/payments/", uploads_text)
            self.assertIn(">Загрузить</button>", uploads_text)

            payments = app.list_resident_payments(self.db_path, account)
            self.assertEqual(len(payments), 2)
            self.assertEqual(
                {item["category"] for item in payments},
                {"utilities", "capital"},
            )
            self.assertEqual(sum(item["amount"] for item in payments), 120.75)
            self.assertTrue(
                all(item["payment_date"] == "2026-01-15" for item in payments)
            )
            self.assertTrue(all(item["bank"] == "Банки" for item in payments))

            status, _headers, page = self.request(
                "GET", "/cabinet/payments", cookie=resident_cookie
            )
            cabinet_text = page.decode("utf-8")
            self.assertEqual(status, 200)
            self.assertIn("Мои платежи", cabinet_text)
            self.assertIn(
                "Платежи загружаются в приложение 1 раз в месяц 20-го числа.",
                cabinet_text,
            )
            self.assertIn("Содержание и КУ", cabinet_text)
            self.assertIn("Кап. ремонт", cabinet_text)
            self.assertNotIn("Капремонт", cabinet_text)
            self.assertIn("100,50", cabinet_text)
            self.assertIn("20,25", cabinet_text)
            self.assertIn("Банк", cabinet_text)
            self.assertNotIn("Банки", cabinet_text)
            self.assertIn("15.01.2026", cabinet_text)
            self.assertIn(
                "<thead><tr><th></th><th>Банк</th><th>Сумма</th><th>Дата</th></tr></thead>",
                cabinet_text,
            )
            self.assertNotIn("999,00", cabinet_text)
            self.assertNotIn("Начислено", cabinet_text)
            self.assertNotIn("Сальдо", cabinet_text)

            status, _headers, page = self.request(
                "GET", "/cabinet", cookie=resident_cookie
            )
            self.assertIn(
                'href="/cabinet/payments"', page.decode("utf-8")
            )

    def test_receipt_filename_parser(self) -> None:
        self.assertEqual(
            app.parse_receipt_filename("01.26-1.pdf"), ("1", "2026-01")
        )
        self.assertEqual(
            app.parse_receipt_filename(
                "01.26-1 январь 2026 - кв.1.pdf"
            ),
            ("1", "2026-01"),
        )
        self.assertEqual(
            app.parse_receipt_filename("12.2026-12а.PDF"),
            ("12а", "2026-12"),
        )
        self.assertIsNone(app.parse_receipt_filename("Договор.pdf"))
        self.assertIsNone(app.parse_receipt_filename("13.26-1.pdf"))

    def test_downloads_folder_selection(self) -> None:
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        folder = r"C:\Users\User\Квитанции"
        with mock.patch("app.choose_folder_dialog", return_value=folder):
            status, headers, _body = self.request(
                "GET",
                "/admin/downloads/select-folder",
                cookie=admin_cookie,
            )
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/admin/downloads")

        status, _headers, page = self.request(
            "GET", "/admin/downloads", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        self.assertIn(folder, page.decode("utf-8"))

    def test_cabinet_requires_login_and_admin_rights(self) -> None:
        status, headers, _body = self.request("GET", "/cabinet")
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/login")

        account = self.unique_account()
        phone = self.unique_phone()
        form = {
            "login": account,
            "phone": phone,
        }
        _status, headers, _body = self.form_request("POST", "/register", form)
        resident_cookie = self.session_cookie(headers)

        status, _headers, _body = self.request(
            "GET", "/admin", cookie=resident_cookie
        )
        self.assertEqual(status, 403)

        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        status, headers, _body = self.request(
            "GET", "/cabinet", cookie=admin_cookie
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/admin")

    def test_messages_and_announcements_flow(self) -> None:
        account = self.unique_account()
        phone = self.unique_phone()
        form = {
            "login": account,
            "phone": phone,
        }
        _status, headers, _body = self.form_request("POST", "/register", form)
        resident_cookie = self.session_cookie(headers)
        message_text = f"Сообщение {uuid.uuid4().hex[:8]}"

        with mock.patch(
            "app.send_admin_message_email", return_value=None
        ):
            status, headers, _body = self.form_request(
                "POST",
                "/cabinet/messages",
                {"body": message_text},
                cookie=resident_cookie,
            )
        self.assertEqual(status, 303)
        self.assertIn("message_sent", headers["location"])

        status, _headers, page = self.request(
            "GET", "/cabinet/messages", cookie=resident_cookie
        )
        self.assertEqual(status, 200)
        page_text = page.decode("utf-8")
        self.assertNotIn(message_text, page_text)
        self.assertNotIn("Мои сообщения", page_text)
        self.assertIn(
            "Ваше сообщение будет доставлено в течение 24 часов. "
            "Если у Вас что-то срочное - позвоните в аварийно-диспетчерскую "
            "службу 8-900-000-00-02.",
            page_text,
        )

        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        status, _headers, page = self.request(
            "GET", "/admin/messages", cookie=admin_cookie
        )
        admin_messages_text = page.decode("utf-8")
        self.assertIn(message_text, admin_messages_text)
        self.assertNotIn("Заявки", admin_messages_text)
        self.assertNotIn("Что нужно", admin_messages_text)

        title = f"Объявление {uuid.uuid4().hex[:8]}"
        status, headers, _body = self.form_request(
            "POST",
            "/admin/announcements",
            {"title": title, "body": "Текст объявления для жителей.", "ttl_amount": "24", "ttl_unit": "hours"},
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("announcement_added", headers["location"])

        status, _headers, body = self.request("GET", "/api/announcements")
        payload = self.json_body(body)
        self.assertEqual(status, 200)
        self.assertTrue(
            any(item["title"] == title for item in payload["announcements"])
        )

        connection = sqlite3.connect(self.db_path)
        try:
            row = connection.execute(
                "SELECT id FROM announcements WHERE title = ?", (title,)
            ).fetchone()
        finally:
            connection.close()
        self.assertIsNotNone(row)
        announcement_id = int(row[0])

        status, headers, _body = self.form_request(
            "POST",
            f"/admin/announcements/{announcement_id}/delete",
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("announcement_deleted", headers["location"])
        status, _headers, body = self.request("GET", "/api/announcements")
        payload = self.json_body(body)
        self.assertFalse(
            any(item["title"] == title for item in payload["announcements"])
        )

    def test_message_is_saved_when_mail_fails(self) -> None:
        account = self.unique_account()
        phone = self.unique_phone()
        _status, headers, _body = self.form_request(
            "POST", "/register", {"login": account, "phone": phone}
        )
        resident_cookie = self.session_cookie(headers)
        message_text = f"Письмо не ушло {uuid.uuid4().hex[:8]}"

        with mock.patch(
            "app.send_admin_message_email",
            return_value="SMTP не настроен.",
        ):
            status, headers, _body = self.form_request(
                "POST",
                "/cabinet/messages",
                {"body": message_text},
                cookie=resident_cookie,
            )
        self.assertEqual(status, 303)
        self.assertIn("mail_failed", headers["location"])

        status, _headers, page = self.request(
            "GET",
            f"/cabinet/messages?error={headers['location'].split('=')[-1]}",
            cookie=resident_cookie,
        )
        self.assertEqual(status, 200)
        self.assertIn(
            "Сообщение сохранено, но письмо на почту не отправлено.",
            page.decode("utf-8"),
        )

        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        status, _headers, page = self.request(
            "GET", "/admin/messages", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        self.assertIn(message_text, page.decode("utf-8"))

    def test_announcement_ttl_and_archive(self) -> None:
        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        text = f"Архивное объявление {uuid.uuid4().hex[:8]}"

        status, headers, _body = self.form_request(
            "POST",
            "/admin/announcements",
            {"body": text, "ttl_amount": "2", "ttl_unit": "days"},
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        self.assertIn("announcement_added", headers["location"])

        connection = sqlite3.connect(self.db_path)
        try:
            row = connection.execute(
                "SELECT id FROM announcements WHERE body = ?", (text,)
            ).fetchone()
        finally:
            connection.close()
        self.assertIsNotNone(row)
        announcement_id = int(row[0])

        status, _headers, body = self.request("GET", "/api/announcements")
        self.assertTrue(
            any(
                item["body"] == text
                for item in self.json_body(body)["announcements"]
            )
        )

        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute(
                "UPDATE announcements SET expires_at = ? WHERE id = ?",
                ("2020-01-01T00:00:00+00:00", announcement_id),
            )
            connection.commit()
        finally:
            connection.close()

        status, _headers, body = self.request("GET", "/api/announcements")
        self.assertFalse(
            any(
                item["body"] == text
                for item in self.json_body(body)["announcements"]
            )
        )

        status, _headers, archive = self.request(
            "GET", "/admin/archive", cookie=admin_cookie
        )
        archive_text = archive.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertIn(text, archive_text)
        self.assertIn("Истекло", archive_text)

        status, headers, _body = self.form_request(
            "POST",
            f"/admin/announcements/{announcement_id}/delete",
            cookie=admin_cookie,
        )
        self.assertEqual(status, 303)
        status, _headers, archive = self.request(
            "GET", "/admin/archive", cookie=admin_cookie
        )
        self.assertIn("Удалено", archive.decode("utf-8"))

    def test_meter_submission_builds_filled_excel(self) -> None:
        payload = {
            "apartment": "201",
            "electricity": "100,5",
            "cold_water": "",
            "hot_water": "20",
            "gas": "",
        }
        status, _headers, body = self.request(
            "POST", "/api/meter-submissions", payload
        )
        self.assertEqual(status, 201)
        self.assertIn("Показания за квартиру 201", self.json_body(body)["message"])

        status, _headers, _body = self.request(
            "POST",
            "/api/meter-submissions",
            {
                "apartment": "201",
                "electricity": "101",
                "cold_water": "",
                "hot_water": "21",
                "gas": "",
            },
        )
        self.assertEqual(status, 201)

        status, _headers, _body = self.request(
            "POST", "/api/meter-submissions", {"apartment": "202"}
        )
        self.assertEqual(status, 400)

        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        status, _headers, page = self.request(
            "GET", "/admin/meter-readings", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        self.assertIn("201", page.decode("utf-8"))

        status, headers, workbook_body = self.request(
            "GET", "/admin/meter-readings.xlsx", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        self.assertIn("application/octet-stream", headers["content-type"])
        self.assertIn("attachment", headers["content-disposition"])

        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(workbook_body))
        sheet = workbook.active
        self.assertEqual(sheet.max_row, 2)
        self.assertEqual(sheet["A1"].value, "Дата")
        self.assertEqual(sheet["B1"].value, " Квартира")
        self.assertEqual(sheet["A2"].number_format, "DD.MM.YYYY")
        self.assertIsNotNone(sheet["A2"].value)
        self.assertEqual(sheet["B2"].value, 201)
        self.assertEqual(sheet["C2"].value, 101)
        self.assertEqual(sheet["E2"].value, 21)
        self.assertIsNone(sheet["D2"].value)
        self.assertIsNone(sheet["F2"].value)

    def test_old_month_readings_are_not_shown_or_exported(self) -> None:
        with mock.patch("app.current_period", return_value="2025-01"):
            app.save_meter_submission(
                self.db_path,
                {"apartment": "301", "electricity": 1.0},
            )

        status, _headers, _body = self.request(
            "POST",
            "/api/meter-submissions",
            {"apartment": "302", "electricity": "2"},
        )
        self.assertEqual(status, 201)

        admin_cookie = self.login_cookie("admin", TEST_ADMIN_PASSWORD)
        status, _headers, page = self.request(
            "GET", "/admin/meter-readings", cookie=admin_cookie
        )
        self.assertEqual(status, 200)
        page_text = page.decode("utf-8")
        self.assertIn("302", page_text)
        self.assertNotIn("301", page_text)

        status, _headers, workbook_body = self.request(
            "GET", "/admin/meter-readings.xlsx", cookie=admin_cookie
        )
        self.assertEqual(status, 200)

        from openpyxl import load_workbook

        sheet = load_workbook(io.BytesIO(workbook_body)).active
        apartments = [
            sheet.cell(row=row_number, column=2).value
            for row_number in range(2, sheet.max_row + 1)
        ]
        self.assertIn(302, apartments)
        self.assertNotIn(301, apartments)

    def test_empty_form_is_rejected_and_not_saved(self) -> None:
        status, _headers, body = self.request("POST", "/api/requests", {})
        data = self.json_body(body)

        self.assertEqual(status, 400)
        self.assertIn("apartment", data["errors"])
        self.assertIn("specialist", data["errors"])
        self.assertIn("purpose", data["errors"])
        self.assertEqual(app.list_requests(self.db_path), [])

    def test_long_purpose_is_rejected(self) -> None:
        status, _headers, body = self.request(
            "POST",
            "/api/requests",
            {"apartment": "12", "specialist": "слесарь", "purpose": "я" * 81},
        )
        data = self.json_body(body)

        self.assertEqual(status, 400)
        self.assertIn("purpose", data["errors"])

    def test_valid_request_is_saved_without_ai(self) -> None:
        status, _headers, body = self.request(
            "POST",
            "/api/requests",
            {
                "apartment": " 12 А ",
                "specialist": "Слесарь",
                "purpose": "  Заменить кран на кухне ",
            },
        )
        data = self.json_body(body)

        self.assertEqual(status, 201)
        request = data["request"]
        self.assertGreaterEqual(request["number"], 1)
        self.assertEqual(request["apartment"], "12а")
        self.assertEqual(request["specialist"], "слесарь")
        self.assertEqual(request["purpose"], "Заменить кран на кухне")
        self.assertEqual(request["status"], "Принята")
        self.assertEqual(request["classification"]["status"], "pending")

        saved = app.list_requests(self.db_path)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["apartment"], "12а")

    def test_malformed_json_is_rejected(self) -> None:
        status, _headers, body = self.request(
            "POST", "/api/requests", raw_body=b"{not json"
        )
        data = self.json_body(body)

        self.assertEqual(status, 400)
        self.assertIn("message", data)

    def test_meter_reading_is_saved_and_then_updated(self) -> None:
        payload = {
            "apartment": "77",
            "meter": "cold_water",
            "value": "123,456",
        }
        status, _headers, body = self.request(
            "POST", "/api/meter-readings", payload
        )
        data = self.json_body(body)

        self.assertEqual(status, 201)
        reading = data["reading"]
        self.assertEqual(reading["apartment"], "77")
        self.assertEqual(reading["meter"], "cold_water")
        self.assertEqual(reading["meter_label"], "Холодная вода")
        self.assertAlmostEqual(reading["value"], 123.456)
        self.assertEqual(reading["period"], app.current_period())
        self.assertIn("приняты", data["message"])

        status, _headers, body = self.request(
            "POST",
            "/api/meter-readings",
            {"apartment": "77", "meter": "cold_water", "value": "130"},
        )
        data = self.json_body(body)

        self.assertEqual(status, 200)
        self.assertAlmostEqual(data["reading"]["value"], 130.0)
        self.assertIn("обновлены", data["message"])

    def test_meter_reading_below_previous_is_rejected(self) -> None:
        app.save_meter_reading(
            self.db_path, "78", "hot_water", "2000-01", 100.0
        )

        status, _headers, body = self.request(
            "POST",
            "/api/meter-readings",
            {"apartment": "78", "meter": "hot_water", "value": "50"},
        )
        data = self.json_body(body)

        self.assertEqual(status, 400)
        self.assertIn("value", data["errors"])

    def test_invalid_meter_reading_is_rejected(self) -> None:
        status, _headers, body = self.request(
            "POST",
            "/api/meter-readings",
            {"apartment": "12", "meter": "gas", "value": "abc"},
        )
        data = self.json_body(body)

        self.assertEqual(status, 400)
        self.assertIn("meter", data["errors"])
        self.assertIn("value", data["errors"])

    def test_unknown_post_route_returns_404(self) -> None:
        status, _headers, body = self.request("POST", "/api/unknown", {})
        self.assertEqual(status, 404)
        self.assertIn("error", self.json_body(body))


if __name__ == "__main__":
    unittest.main()
