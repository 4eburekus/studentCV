"""Сопоставление ФИО из таблицы студентов с именами эталонных фотографий.

Фотографии названы человеком, а имена пришли из xls: различия в регистре,
висячих пробелах и «ё/е» не должны превращать студента в незнакомца.
"""

from __future__ import annotations

import re

import unicodedata

SEPARATORS = re.compile(r"[\s_\-.,]+")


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
