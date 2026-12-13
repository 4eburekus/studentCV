"""Поиск и открытие эталонной фотографии штатными средствами Windows.

Эталоны живут в data/photos/. «Первый» из нескольких выбирается предсказуемо:
сначала записанные в базу (по ним человека узнают), внутри — естественный
порядок имён, чтобы «2.jpg» шёл раньше «10.jpg», как в проводнике.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from . import config, names

DIGITS = re.compile(r"(\d+)")


def natural_key(path: Path) -> list:
    """Порядок имён, который ожидает человек: «2» раньше «10».

    Обычная сортировка строк ставит «Иванов 10.jpg» перед «Иванов 2.jpg», и
    «первый эталон» оказывался не тем, который виден в папке первым.
    """

    parts = DIGITS.split(path.name.lower())

    return [int(part) if part.isdigit() else part for part in parts]


def reference_files(db, student_id: int, photos_dir: Path | None = None) -> list[Path]:
    """Фотографии студента: сначала загруженные в базу, затем файлы по ФИО.

    Приоритет записей из базы осознанный: показываем именно тот снимок, по
    которому человека узнают. Второй проход нужен для честной диагностики —
    снимок с мелким лицом в базу не попал, и без него клик по ФИО показал бы
    «эталонов нет» там, где файл лежит рядом с приложением.

    Внутри обеих групп порядок естественный по имени, поэтому «первый» одинаков
    при повторных кликах и между запусками.
    """

    folder = Path(photos_dir or config.PHOTOS_DIR)

    student = db.conn.execute(
        "SELECT full_name FROM students WHERE id = ?", (student_id,)
    ).fetchone()

    if student is None:
        return []

    found: list[Path] = []
    seen: set[str] = set()
    in_db: list[Path] = []

    for row in db.references_for(student_id):
        path = folder / row["file_name"]

        if path.is_file() and str(path) not in seen:
            seen.add(str(path))
            in_db.append(path)

    wanted = names.normalize(student["full_name"])
    extra: list[Path] = []

    if wanted and folder.is_dir():
        for path in folder.iterdir():
            if not path.is_file() or path.suffix.lower() not in config.IMAGE_EXTENSIONS:
                continue

            if str(path) in seen:
                continue

            if names.normalize(path.stem) == wanted:
                seen.add(str(path))
                extra.append(path)

    found.extend(sorted(in_db, key=natural_key))
    found.extend(sorted(extra, key=natural_key))

    return found


def open_as_dialog(path: Path) -> str | None:
    """Штатный Windows-выбор приложения «Как открыть этот файл?».

    Сначала глагол openas, затем shell32,OpenAs_RunDLLW. На этой машине глагола
    нет в реестре (HKCR\\*\\shell\\openas и jpegfile\\shell\\openas отсутствуют),
    и startfile кидает WinError 1155 — проверенный путь rundll32, он показывает
    современный выбор приложений Windows 10.

    Используется W-экспорт: он подтверждён живьём на имени с пробелами и
    кириллицей («Анджелина Джоли.jpg»).
    """

    if sys.platform != "win32":
        return open_file(path)

    try:
        os.startfile(str(path), "openas")
        return None
    except OSError:
        pass

    # Путь отдельным аргументом: list2cmdline закроет его сам, пробелы не помеха.
    return _spawn(["rundll32.exe", "shell32.dll,OpenAs_RunDLLW", str(path)])


def _spawn(args: list[str]) -> str | None:
    try:
        subprocess.Popen(args)
    except OSError as error:
        return f"{type(error).__name__}: {error}"

    return None


def open_file(path: Path, operation: str | None = None) -> str | None:
    """Открывает файл системным способом. Возвращает текст ошибки или None.

    operation="openas" — штатный Windows-выбор приложения; без него —
    просмотрщик по умолчанию.
    """

    if operation == "openas":
        return open_as_dialog(path)

    try:
        if sys.platform == "win32":
            os.startfile(str(path))
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(path)])
    except OSError as error:
        return f"{type(error).__name__}: {error}"

    return None


def explorer_select_command(path: Path) -> str:
    """Командная строка проводника с выделением файла.

    Форма важна: explorer не разбирает командную строку как обычная программа.
    Нужно /select,"путь" — кавычки ВНУТРИ аргумента. Если передать список
    ["explorer", f"/select,{path}"], Python заберёт в кавычки весь аргумент
    целиком ('/select,D:\\...\\Иванов Иван.jpg'), проводник не распознает
    переключатель и откроет папку по умолчанию («Документы»). Отсюда и
    одиночная строка вместо args-списка.
    """

    return f'explorer.exe /select,"{path}"'


def show_in_folder(path: Path) -> str | None:
    """Показывает файл выделенным в проводнике. Возвращает ошибку или None.

    Успех здесь не проверить: explorer.exe стартует и завершается успешно даже
    когда открыл не то, поэтому проверяем входные данные, а не результат.
    """

    path = Path(path)

    if not path.exists():
        return f"файл не найден: {path}"

    if sys.platform == "win32":
        # Единой строкой: см. explorer_select_command — список аргументов даёт
        # неверную форму, и проводник открывает «Документы» вместо нужной папки.
        return _spawn(explorer_select_command(path))

    return open_file(path.parent)
