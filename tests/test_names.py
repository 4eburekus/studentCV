"""Нормализация ФИО и сопоставление имён эталонов со студентами.

Перенос selfcheck.check_names в pytest + покрытие правил, которые исторически
ломались: подчёркивания в именах файлов и неоднозначное совпадение.
"""

import pytest

from attendance_app.names import NameIndex, normalize

STUDENTS = (
    {"id": 1, "full_name": "Иванов Иван Иванович"},
    {"id": 2, "full_name": "Петров Пётр Петрович"},
    {"id": 3, "full_name": "Сидорова Анна Михайловна"},
)


def make_index(rows=STUDENTS):
    return NameIndex([dict(row) for row in rows])


# --------------------------------------------------------------------------- #
# normalize
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Иванов Иван Иванович", "иванов иван иванович"),
        ("  ИВАНОВ   Иван ё ", "иванов иван е"),
        ("Петров Пётр", "петров петр"),
        ("Иванов_Иван_Иванович", "иванов иван иванович"),
        ("Иванов-Иванов Иван", "иванов иванов иван"),
        ("Иванов, Иван, Иванович", "иванов иван иванович"),
        ("", ""),
        ("   ", ""),
        (None, ""),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == expected, f"«{raw}» нормализуется не так, как ожидалось"


def test_normalize_matches_file_stem_to_table_name():
    """Имя файла и имя из таблицы должны сходиться после нормализации."""

    from_path = normalize("Иванов_Иван_Иванович.jpg".replace(".jpg", ""))
    from_table = normalize("  ИВАНОВ   ИВАН   ИВАНОВИЧ ")

    assert from_path == from_table == "иванов иван иванович"


def test_normalize_is_stable_for_repeated_calls():
    assert normalize(normalize("Ёлкин ЁЁ Ё")) == normalize("Ёлкин ЁЁ Ё")


# --------------------------------------------------------------------------- #
# NameIndex.find
# --------------------------------------------------------------------------- #


def test_find_exact_match():
    assert make_index().find("иванов иван иванович") == 1, "точное совпадение не найдено"


def test_find_matches_underscore_file_name():
    """Файл «Иванов_Иван_Иванович» — это тот же студент, что и в таблице."""

    assert make_index().find("Иванов_Иван_Иванович") == 1, "подчёркивания не сводятся к пробелам"


def test_find_is_case_and_yo_insensitive():
    index = make_index()

    assert index.find("ПЕТРОВ    ПЁТР    ПЕТРОВИЧ") == 2, "регистр, ё и пробелы ломают поиск"


def test_find_unknown_name_returns_none():
    assert make_index().find("Фамилин Фёдор") is None, "несуществующий студент не должен находиться"


def test_find_empty_returns_none():
    index = make_index()

    assert index.find("") is None, "пустая строка не должна ни с кем совпасть"
    assert index.find("   ") is None, "пробелы — это тоже пустое имя"


def test_find_ambiguous_returns_none():
    """Несколько кандидатов по уточнению — отказ, а не угадывание."""

    index = make_index(
        (
            {"id": 10, "full_name": "Иванов Иван Иванович"},
            {"id": 11, "full_name": "Иванов Иван Петрович"},
        )
    )

    assert index.find("иванов иван") is None, "неоднозначное совпадение должно давать None"


def test_find_unique_prefix_match():
    index = make_index(
        (
            {"id": 10, "full_name": "Иванов Иван Иванович"},
            {"id": 11, "full_name": "Сидорова Анна Михайловна"},
        )
    )

    assert index.find("иванов иван") == 10, "единственный кандидат по началу имени находится"


def test_find_prefers_exact_over_prefix():
    index = make_index(
        (
            {"id": 10, "full_name": "Иванов Иван"},
            {"id": 11, "full_name": "Иванов Иван Иванович"},
        )
    )

    assert index.find("Иванов Иван Иванович") == 11, "точное совпадение перекрывает уточнение"


def test_empty_index_finds_nothing():
    assert NameIndex([]).find("иванов иван иванович") is None, "пустой индекс не должен ничего вернуть"


# --------------------------------------------------------------------------- #
# display_name
# --------------------------------------------------------------------------- #


def test_display_name_returns_original_spelling():
    assert make_index().display_name(2) == "Петров Пётр Петрович", "должно отдаваться имя из таблицы"


def test_display_name_unknown_id_falls_back():
    assert make_index().display_name(999) == "#999", "для неизвестного id ожидается заглушка"
