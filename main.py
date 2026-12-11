"""Точка входа: python main.py"""

from __future__ import annotations

import sys
from pathlib import Path

# Позволяет запускать файл напрямую, без установки пакета в окружение.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from attendance_app.config import ensure_dirs
from attendance_app.main_window import build_app


def main() -> int:
    ensure_dirs()

    app, window = build_app()
    window.show()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
