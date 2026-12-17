"""Запуск существующего HTTP-приложения через WSGI (Passenger/ISPmanager).

Приложение написано как обычный HTTP-сервер на ``http.server``. На
виртуальном хостинге Reg.ru Python запускается через Passenger, который
ожидает WSGI-функцию. Этот мост поднимает локальный HTTP-сервер приложения
внутри процесса Passenger и перенаправляет ему запросы.

Наружу локальный порт не открывается: он доступен только на 127.0.0.1.
"""

from __future__ import annotations

import atexit
import http.client
import os
import threading
from pathlib import Path

import app
from classifier import load_env_file

BASE_DIR = Path(__file__).resolve().parent
load_env_file(BASE_DIR / ".env")

_lock = threading.Lock()
_server = None
_server_thread: threading.Thread | None = None
_server_port: int | None = None
_server_pid: int | None = None


def _ensure_server() -> int:
    global _server, _server_thread, _server_port, _server_pid
    with _lock:
        if (
            _server is not None
            and _server_port is not None
            and _server_pid == os.getpid()
            and _server_thread is not None
            and _server_thread.is_alive()
        ):
            return _server_port

        # Passenger может предзагружать приложение и форкать процессы.
        # После форка поток старого сервера не существует, поэтому поднимаем
        # новый сервер в новом процессе.
        if _server is not None and _server_pid != os.getpid():
            try:
                _server.server_close()
            except OSError:
                pass
            _server = None

        db_path = Path(
            os.environ.get(
                "TSZH_DB_PATH", str(BASE_DIR / "data" / "requests.db")
            )
        )
        _server = app.make_server("127.0.0.1", 0, db_path)
        _server_port = int(_server.server_address[1])
        _server_pid = os.getpid()
        _server_thread = threading.Thread(
            target=_server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="tszh-local-http",
            daemon=True,
        )
        _server_thread.start()
        return _server_port


@atexit.register
def _shutdown() -> None:
    global _server
    if _server is not None and _server_pid == os.getpid():
        try:
            _server.shutdown()
            _server.server_close()
        except OSError:
            pass


def _proxy_request(environ: dict[str, object]) -> tuple[int, str, list[tuple[str, str]], bytes]:
    port = _ensure_server()
    method = str(environ.get("REQUEST_METHOD") or "GET")
    script_name = str(environ.get("SCRIPT_NAME") or "")
    path_info = str(environ.get("PATH_INFO") or "")
    query = str(environ.get("QUERY_STRING") or "")
    path = f"{script_name}{path_info}" or "/"
    if query:
        path = f"{path}?{query}"

    length = 0
    raw_length = environ.get("CONTENT_LENGTH")
    if raw_length:
        try:
            length = max(0, int(str(raw_length)))
        except ValueError:
            length = 0
    body = b""
    if length:
        stream = environ.get("wsgi.input")
        if stream is not None:
            body = stream.read(length)

    headers: dict[str, str] = {}
    for key, value in environ.items():
        if key.startswith("HTTP_"):
            headers[key[5:].replace("_", "-")] = str(value)
    content_type = environ.get("CONTENT_TYPE")
    if content_type:
        headers["Content-Type"] = str(content_type)
    if length:
        headers["Content-Length"] = str(length)
    if "Host" not in headers:
        server_name = str(environ.get("SERVER_NAME") or "127.0.0.1")
        server_port = str(environ.get("SERVER_PORT") or "")
        if server_port and server_port not in {"80", "443"}:
            headers["Host"] = f"{server_name}:{server_port}"
        else:
            headers["Host"] = server_name

    connection = http.client.HTTPConnection(
        "127.0.0.1", port, timeout=180
    )
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        data = response.read()
        response_headers: list[tuple[str, str]] = []
        for name, value in response.getheaders():
            if name.lower() in {
                "connection",
                "transfer-encoding",
                "keep-alive",
                "proxy-authenticate",
                "proxy-authorization",
                "te",
                "trailer",
                "upgrade",
            }:
                continue
            response_headers.append((name, value))
        return response.status, response.reason, response_headers, data
    finally:
        connection.close()


def application(environ, start_response):
    try:
        status, reason, headers, body = _proxy_request(environ)
        start_response(f"{status} {reason}", headers)
        return [body]
    except Exception:
        import traceback

        traceback.print_exc()
        start_response(
            "500 Internal Server Error",
            [("Content-Type", "text/plain; charset=utf-8")],
        )
        return ["Ошибка запуска приложения.".encode("utf-8")]
