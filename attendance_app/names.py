"""Сопоставление ФИО из таблицы студентов с именами эталонных фотографий.

Фотографии названы человеком, а имена пришли из xls: различия в регистре,
висячих пробелах и «ё/е» не должны превращать студента в незнакомца.
"""

from __future__ import annotations

import re

import unicodedata

SEPARATORS = re.compile(r"[\s_\-.,]+")

GROUP_SPACES = re.compile(r"\s+")


def clean_group(value: str) -> str:
    """Вид номера группы для записи в БД: без висячих и двойных пробелов.

    Регистр сохраняем: «23-ИСбо-4б» — так его написала учебная часть, и
    приводить к верхнему регистру значит менять то, что видит пользователь.
    """

    return GROUP_SPACES.sub(" ", str(value or "").strip())


def group_key(value: str) -> str:
    """Ключ группы для сравнения: регистронезависимо и без пробелов.

    Сравнение групп в SQL не спасает: NOCASE и lower() в SQLite складывают
    только ASCII, а группы кириллицей. Поэтому «ис-21» и «ИС-21» считаем одной
    группой на уровне Python, а не запроса.
    """

    return GROUP_SPACES.sub("", str(value or "").strip()).casefold()


def normalize(value: str) -> str:
    """Вид имени, по которому сравниваем: нижний регистр, ё->е, один пробел.

    Подчёркивания и дефисы становятся пробелами: файлы называют
    «Иванов_Иван_Иванович.jpg», а в xls то же имя записано через пробел.
    """

    if not value:
        return ""

    text = unicodedata.normalize("NFC", str(value)).strip().lower()
    text = text.replace("ё", "е")
    text = SEPARATORS.sub(" ", text)

    return text.strip()


class NameIndex:
    """Индекс «нормализованное имя -> id студента» с поиском по уточнению."""

    def __init__(self, students):
        self.by_name: dict[str, int] = {}
        self.display: dict[int, str] = {}

        for student in students:
            key = normalize(student["full_name"])

            if key:
                self.by_name.setdefault(key, student["id"])
                self.display[student["id"]] = student["full_name"]

    def find(self, name: str) -> int | None:
        """Точное совпадение после нормализации, иначе совпадение по началу.

        Уточнение нужно для файлов вида «Иванов_Иван_Иванович»: в xls имя
        короче, чем имя в названии фото, и наоборот.
        """

        key = normalize(name)

        if not key:
            return None

        if key in self.by_name:
            return self.by_name[key]

        candidates = [value for item, value in self.by_name.items() if item in key or key in item]

        if len(candidates) == 1:
            return candidates[0]

        return None

    def display_name(self, student_id: int) -> str:
        return self.display.get(student_id, f"#{student_id}")
