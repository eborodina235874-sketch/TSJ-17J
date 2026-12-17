"""Точка входа Passenger для виртуального хостинга Reg.ru/ISPmanager."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from wsgi_bridge import application  # noqa: E402,F401
