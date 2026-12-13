"""Слой данных: студенты, журналы, отметки, эталоны, настройки.

Перенос selfcheck.check_db в pytest. Правила, которые здесь защищаются, —
реальные требования проекта: журнал как отдельная сущность (отметки двух
журналов независимы), каскадное удаление, предел эталонов, JSON в настройках.
"""

from datetime import date, timedelta

import numpy as np
import pytest

from attendance_app import config
from attendance_app.db import Database

EMBEDDING_SIZE = 512


def vector(scale=1.0):
    """Эмбеддинг вида как у FaceMatcher: float32, длина 512."""

    return (np.ones(EMBEDDING_SIZE, dtype=np.float32) * scale).tolist()


# --------------------------------------------------------------------------- #
# Студенты: UNIQUE(group_number, full_name)
# --------------------------------------------------------------------------- #


def test_add_student_returns_id(db):
    student_id = db.add_student("Иванов Иван Иванович", "ИС-21")

    assert isinstance(student_id, int) and student_id > 0, "должен возвращаться id студента"


def test_duplicate_student_returns_none(db):
    first = db.add_student("Иванов Иван Иванович", "ИС-21")
    second = db.add_student("Иванов Иван Иванович", "ИС-21")

    assert second is None, "дубль карточки должен возвращать None"
    assert len(db.students()) == 1, "дубль попал в справочник"
    assert db.students()[0]["id"] == first


def test_same_name_other_group_is_other_student(db):
    first = db.add_student("Иванов Иван Иванович", "ИС-21")
    second = db.add_student("Иванов Иван Иванович", "ИС-22")

    assert second is not None and second != first, "тот же ФИО в другой группе — другой студент"
    assert len(db.students()) == 2


def test_add_student_normalizes_group_spaces(db):
    db.add_student("Иванов Иван Иванович", "  ИС-21   ")

    assert db.groups() == ["ИС-21"], "висячие пробелы в номере группы должны срезаться"


def test_update_student_rejects_duplicate(db):
    db.add_student("Иванов Иван Иванович", "ИС-21")
    other = db.add_student("Петров Пётр Петрович", "ИС-21")

    assert db.update_student(other, "Иванов Иван Иванович", "ИС-21") is False, (
        "обновление не должно превращать студента в дубль"
    )
    assert len(db.students()) == 2


def test_students_filtered_by_group_and_query(db, seeded):
    assert len(db.students(group_number="ИС-21")) == 3, "в группе ИС-21 три студента"
    assert len(db.students(group_number="ИС-22")) == 2, "в группе ИС-22 два студента"
    assert [r["full_name"] for r in db.students(query="Кузнецов")] == [
        "Кузнецов Дмитрий Сергеевич"
    ]


def test_student_group_and_by_name(db, seeded):
    student_id = seeded["ids"]["Петров Пётр Петрович"]

    assert db.student_group(student_id) == "ИС-21"
    assert db.student_group(10 ** 6) is None, "для несуществующего id ожидается None"
    assert db.student_by_name("Петров Пётр Петрович", "ИС-21")["id"] == student_id
    assert db.student_by_name("Петров Пётр Петрович", "ИС-22") is None


# --------------------------------------------------------------------------- #
# Каскадное удаление
# --------------------------------------------------------------------------- #


def test_delete_student_removes_references_and_marks(db, seeded):
    student_id = seeded["ids"]["Иванов Иван Иванович"]
    day = seeded["days"][0]

    db.add_reference(student_id, "ivanov.jpg", vector(), face_px=120)
    db.mark(seeded["journal_id"], student_id, day, config.STATUS_LATE, "09:00:00")

    db.delete_student(student_id)

    assert db.references_for(student_id) == [], "эталоны остались после удаления студента"
    assert db.get_mark(seeded["journal_id"], student_id, day) is None, (
        "отметки остались после удаления студента"
    )


def test_delete_student_keeps_other_groups(db, seeded):
    victim = seeded["ids"]["Иванов Иван Иванович"]

    db.delete_student(victim)

    survivors = {row["full_name"] for row in db.students()}

    assert victim not in [row["id"] for row in db.students()]
    assert survivors == {
        "Петров Пётр Петрович",
        "Сидорова Анна Михайловна",
        "Кузнецов Дмитрий Сергеевич",
        "Смирнова Екатерина Олеговна",
    }, "удаление задело студентов других групп"
    # Отметки были только у студентов группы журнала: после удаления одного
    # остаётся (число студентов - 1) колонок-дней.
    assert db.record_count(seeded["journal_id"]) == (len(seeded["group_students"]) - 1) * len(
        seeded["days"]
    ), (
        "отметки остальных студентов должны сохраниться"
    )


def test_delete_journal_keeps_students_and_other_journals(db, seeded):
    removed = db.delete_journal(seeded["journal_id"])

    assert removed["marks"] == seeded["marks"], removed
    assert removed["days"] == len(seeded["days"]), removed
    assert len(db.students()) == 5, "журнал не должен удалять студентов"
    assert db.record_count(seeded["other_journal_id"]) == 0
    assert db.record_count() == 0, "отметки журнала не удалились каскадом"


# --------------------------------------------------------------------------- #
# Журналы
# --------------------------------------------------------------------------- #


def test_add_journal_unique_pair(db, seeded):
    assert db.add_journal("Математический анализ", "ИС-21") is None, (
        "повторная пара (дисциплина, группа) должна возвращать None"
    )
    assert db.add_journal("Физика", "ИС-22") is not None, (
        "та же дисциплина в другой группе — другой журнал"
    )


@pytest.mark.parametrize("subject, group", [("", "ИС-21"), ("Математика", ""), (None, None)])
def test_add_journal_requires_both(db, subject, group):
    with pytest.raises(ValueError):
        db.add_journal(subject, group)


def test_journal_title_and_lookup(db, seeded):
    row = db.get_journal(seeded["journal_id"])

    assert db.journal_title(row) == "Математический анализ — ИС-21"
    assert db.journal_by_name("Математический анализ", "ИС-21")["id"] == seeded["journal_id"]
    assert db.get_journal(None) is None


def test_journal_counters(db, seeded):
    row = db.get_journal(seeded["journal_id"])

    assert row["day_count"] == len(seeded["days"]), row["day_count"]
    assert row["mark_count"] == seeded["marks"], row["mark_count"]
    assert row["student_count"] == 3, row["student_count"]


def test_students_of_journal(db, seeded):
    assert len(db.students_of_journal(seeded["journal_id"])) == 3
    assert len(db.students_of_journal(seeded["second_journal_id"])) == 2
    assert db.students_of_journal(10 ** 6) == []


def test_journals_filtered_by_group(db, seeded):
    assert {r["subject"] for r in db.journals("ИС-21")} == {"Математический анализ", "Физика"}
    assert {r["subject"] for r in db.journals("ИС-22")} == {"Математический анализ"}
    assert len(db.journals()) == 3
    assert db.journal_groups() == ["ИС-21", "ИС-22"]


# --------------------------------------------------------------------------- #
# Отметки: journal_id первым аргументом, независимость журналов
# --------------------------------------------------------------------------- #


def test_mark_signature_journal_first(db, seeded):
    student_id = seeded["ids"]["Петров Пётр Петрович"]
    day = seeded["days"][0]

    db.mark(seeded["journal_id"], student_id, day, config.STATUS_PRESENT, "08:30:00")

    mark = db.get_mark(seeded["journal_id"], student_id, day)

    assert mark["status"] == config.STATUS_PRESENT
    assert mark["arrival_time"] == "08:30:00"
    assert mark["manual"] == 0


def test_marks_of_two_journals_are_independent(db, seeded):
    student_id = seeded["ids"]["Петров Пётр Петрович"]
    day = seeded["days"][0]

    db.mark(seeded["journal_id"], student_id, day, config.STATUS_LATE, "09:00:00")

    assert db.get_mark(seeded["other_journal_id"], student_id, day) is None, (
        "отметка одного журнала видна в другом"
    )

    db.mark(seeded["other_journal_id"], student_id, day, config.STATUS_ABSENT, None)

    assert db.get_mark(seeded["journal_id"], student_id, day)["status"] == config.STATUS_LATE, (
        "второй журнал перезаписал отметку первого"
    )
    assert db.get_mark(seeded["other_journal_id"], student_id, day)["status"] == (
        config.STATUS_ABSENT
    )


def test_delete_mark_touches_only_one_journal(db, seeded):
    student_id = seeded["ids"]["Сидорова Анна Михайловна"]
    day = seeded["days"][1]

    db.mark(seeded["journal_id"], student_id, day, config.STATUS_PRESENT, "08:35:00")
    db.mark(seeded["other_journal_id"], student_id, day, config.STATUS_PRESENT, "08:36:00")

    db.delete_mark(seeded["journal_id"], student_id, day)

    assert db.get_mark(seeded["journal_id"], student_id, day) is None
    assert db.get_mark(seeded["other_journal_id"], student_id, day) is not None, (
        "delete_mark снял отметку чужого журнала"
    )


def test_delete_mark_missing_is_silent(db, seeded):
    db.delete_mark(
        seeded["journal_id"], seeded["ids"]["Петров Пётр Петрович"], seeded["today"]
    )  # несуществующая отметка не должна бросать


def test_mark_overwrites_status(db, seeded):
    student_id = seeded["ids"]["Петров Пётр Петрович"]
    day = seeded["days"][0]

    db.mark(seeded["journal_id"], student_id, day, config.STATUS_ABSENT, None)
    db.mark(seeded["journal_id"], student_id, day, config.STATUS_PRESENT, "08:30:00")

    mark = db.get_mark(seeded["journal_id"], student_id, day)

    assert mark["status"] == config.STATUS_PRESENT and mark["arrival_time"] == "08:30:00"
    assert db.record_count(seeded["journal_id"]) == seeded["marks"], (
        "повторная отметка создала вторую строку"
    )


# --------------------------------------------------------------------------- #
# keep_time и manual
# --------------------------------------------------------------------------- #


def test_mark_without_keep_time_clears_arrival(db, seeded):
    student_id = seeded["ids"]["Петров Пётр Петрович"]
    day = seeded["days"][0]

    db.mark(seeded["journal_id"], student_id, day, config.STATUS_PRESENT, "08:40:00")
    db.mark(seeded["journal_id"], student_id, day, config.STATUS_ABSENT)

    assert db.get_mark(seeded["journal_id"], student_id, day)["arrival_time"] is None, (
        "обычная перестановка статуса обязана очищать время"
    )


def test_keep_time_preserves_arrival(db, seeded):
    student_id = seeded["ids"]["Петров Пётр Петрович"]
    day = seeded["days"][0]

    db.mark(seeded["journal_id"], student_id, day, config.STATUS_LATE, "08:55:00")
    db.mark(
        seeded["journal_id"],
        student_id,
        day,
        config.STATUS_ABSENT,
        None,
        manual=True,
        keep_time=True,
    )

    mark = db.get_mark(seeded["journal_id"], student_id, day)

    assert mark["arrival_time"] == "08:55:00", "keep_time потерял время прибытия"
    assert mark["status"] == config.STATUS_ABSENT, "статус не поменялся"
    assert mark["manual"] == 1, "флаг ручного редактирования не записался"


def test_keep_time_on_missing_mark_writes_null_time(db, seeded):
    student_id = seeded["ids"]["Кузнецов Дмитрий Сергеевич"]

    db.mark(
        seeded["second_journal_id"],
        student_id,
        seeded["today"],
        config.STATUS_PRESENT,
        None,
        keep_time=True,
    )

    mark = db.get_mark(seeded["second_journal_id"], student_id, seeded["today"])

    assert mark is not None and mark["arrival_time"] is None, (
        "keep_time на отсутствующей отметке должен создать её без времени"
    )


def test_manual_flag_persisted_and_reset_by_plain_mark(db, seeded):
    """Флаг manual хранится в БД; защита ручной отметки — в cv_service, не здесь."""

    student_id = seeded["ids"]["Смирнова Екатерина Олеговна"]
    day = seeded["days"][0]

    db.mark(
        seeded["second_journal_id"], student_id, day, config.STATUS_PRESENT, "08:30:00", manual=True
    )
    assert db.get_mark(seeded["second_journal_id"], student_id, day)["manual"] == 1

    db.mark(
        seeded["second_journal_id"], student_id, day, config.STATUS_LATE, "09:00:00", manual=False
    )
    assert db.get_mark(seeded["second_journal_id"], student_id, day)["manual"] == 0, (
        "manual=False должен сбрасывать флаг"
    )


def test_seeded_marks_have_expected_statuses(db, seeded):
    """Фикстура seeded расставляет статусы по кругу — проверяем контракт данных."""

    students, days, cells = db.journal(seeded["journal_id"])

    assert len(days) == len(seeded["days"]), "в журнале не все даты фикстуры"
    assert len(students) == 3
    key = (seeded["ids"]["Иванов Иван Иванович"], seeded["days"][0].isoformat())
    assert cells[key]["status"] == config.STATUS_PRESENT, cells[key]["status"]


# --------------------------------------------------------------------------- #
# Даты занятий
# --------------------------------------------------------------------------- #


def test_add_day_is_idempotent_per_journal(db, seeded):
    target = seeded["today"]

    assert db.add_day(seeded["journal_id"], target) is True
    assert db.add_day(seeded["journal_id"], target) is False, "повторное добавление даты не True"
    assert db.add_day(seeded["other_journal_id"], target) is True, (
        "даты журналов не независимы"
    )


def test_days_are_independent_between_journals(db, seeded):
    target = seeded["today"]

    db.add_day(seeded["journal_id"], target)

    assert target in db.registered_days(seeded["journal_id"])
    assert target not in db.registered_days(seeded["other_journal_id"]), (
        "дата одного журнала появилась в другом"
    )


def test_remove_day_returns_removed_mark_count(db, seeded):
    day = seeded["days"][0]

    removed = db.remove_day(seeded["journal_id"], day)

    expected = len(seeded["group_students"])
    assert removed == expected, f"remove_day вернул {removed}, ожидалось {expected} снятых отметок"
    assert day not in db.registered_days(seeded["journal_id"]), "дата осталась в журнале"
    assert db.record_count(seeded["journal_id"]) == (len(seeded["days"]) - 1) * expected


def test_remove_day_of_other_journal_keeps_marks(db, seeded):
    day = seeded["days"][0]

    db.mark(seeded["other_journal_id"], seeded["ids"]["Иванов Иван Иванович"], day,
            config.STATUS_PRESENT, "08:30:00")
    db.remove_day(seeded["journal_id"], day)

    assert db.get_mark(seeded["other_journal_id"], seeded["ids"]["Иванов Иван Иванович"], day), (
        "remove_day снял отметки чужого журнала"
    )


def test_remove_missing_day_returns_zero(db, seeded):
    assert db.remove_day(seeded["journal_id"], seeded["today"]) == 0


def test_dates_with_records(db, seeded):
    assert db.dates_with_records(seeded["journal_id"]) == seeded["days"]
    assert db.dates_with_records(seeded["other_journal_id"]) == []


# --------------------------------------------------------------------------- #
# journal(): столбцы и диапазон
# --------------------------------------------------------------------------- #


def test_journal_shows_added_day_without_marks(db, seeded):
    extra = seeded["today"]

    db.add_day(seeded["journal_id"], extra)

    _students, days, cells = db.journal(seeded["journal_id"])

    assert extra in days, "добавленная дата не стала столбцом"
    assert days == seeded["days"] + [extra], f"столбцы не отсортированы: {days}"
    assert all(
        (row["id"], extra.isoformat()) not in cells for row in db.students("ИС-21")
    ), "на пустой дате появились отметки"


def test_journal_includes_day_with_marks_only(db, seeded):
    """Дата, на которую есть отметка, но нет строки lesson_days, всё равно столбец."""

    ghost = seeded["today"] + timedelta(days=3)

    db.mark(seeded["journal_id"], seeded["ids"]["Петров Пётр Петрович"], ghost,
            config.STATUS_LATE, "09:10:00")

    _students, days, cells = db.journal(seeded["journal_id"])

    assert ghost in days, "отметка без добавленной даты осталась невидимой"
    assert cells[(seeded["ids"]["Петров Пётр Петрович"], ghost.isoformat())]["status"] == (
        config.STATUS_LATE
    )


def test_journal_since_until(db, seeded):
    _students, all_days, _cells = db.journal(seeded["journal_id"])
    assert all_days == seeded["days"]

    _s, clipped, _c = db.journal(seeded["journal_id"], since=seeded["days"][1])
    assert clipped == seeded["days"][1:], f"since не отсёк ранние даты: {clipped}"

    _s, clipped, _c = db.journal(seeded["journal_id"], until=seeded["days"][1])
    assert clipped == seeded["days"][:2], f"until не отсёк поздние даты: {clipped}"

    _s, clipped, _c = db.journal(seeded["journal_id"], since=seeded["days"][1],
                                 until=seeded["days"][1])
    assert clipped == [seeded["days"][1]], clipped


def test_journal_empty_result(db, seeded):
    students, days, cells = db.journal(10 ** 6)

    assert (students, days, cells) == ([], [], {}), "для несуществующего журнала пусто"


def test_journal_cells_key_format(db, seeded):
    _students, _days, cells = db.journal(seeded["journal_id"])

    key = (seeded["ids"]["Иванов Иван Иванович"], seeded["days"][0].isoformat())

    assert key in cells, "ключ ячейки — (student_id, 'ГГГГ-ММ--DD') строкой"


# --------------------------------------------------------------------------- #
# Эталоны
# --------------------------------------------------------------------------- #


def test_add_reference_and_gallery(db, seeded):
    student_id = seeded["ids"]["Иванов Иван Иванович"]

    assert db.add_reference(student_id, "Иванов_Иван_Иванович.jpg", vector(2.0), face_px=140)

    rows = db.references_for(student_id)

    assert len(rows) == 1 and rows[0]["face_px"] == 140
    assert db.students_with_references() == 1

    gallery = db.gallery()

    assert set(gallery) == {student_id}, f"в галерее не тот набор студентов: {list(gallery)}"
    assert isinstance(gallery[student_id], list) and len(gallery[student_id]) == 1
    embedding = gallery[student_id][0]
    assert isinstance(embedding, np.ndarray), "галерея должна отдавать np.ndarray"
    assert embedding.dtype == np.float32, f"dtype {embedding.dtype}, ожидался float32"
    assert embedding.shape == (EMBEDDING_SIZE,), f"длина вектора {embedding.shape}"
    assert np.allclose(embedding, 2.0), "эмбеддинг исказился приround-trip"


def test_gallery_groups_several_references(db, seeded):
    student_id = seeded["ids"]["Петров Пётр Петрович"]

    db.add_reference(student_id, "a.jpg", vector(1.0))
    db.add_reference(student_id, "b.jpg", vector(3.0))

    gallery = db.gallery()

    assert len(gallery[student_id]) == 2, "эталоны одного студента не сгруппированы в список"
    assert {float(v[0]) for v in gallery[student_id]} == {1.0, 3.0}


def test_add_reference_updates_same_file_name(db, seeded):
    """Тот же file_name обновляет запись, а не добавляет вторую."""

    student_id = seeded["ids"]["Сидорова Анна Михайловна"]

    db.add_reference(student_id, "photo.jpg", vector(1.0), face_px=100)
    db.add_reference(student_id, "photo.jpg", vector(5.0), face_px=220)

    rows = db.references_for(student_id)

    assert len(rows) == 1, f"дубль по file_name: {len(rows)} записей"
    assert rows[0]["face_px"] == 220, "face_px не обновился"
    assert float(db.gallery()[student_id][0][0]) == 5.0, "эмбеддинг не обновился"


def test_reference_limit(db, seeded):
    student_id = seeded["ids"]["Кузнецов Дмитрий Сергеевич"]

    accepted = [
        db.add_reference(student_id, f"face_{n}.jpg", vector(n + 1))
        for n in range(config.MAX_REFERENCES + 1)
    ]

    assert accepted[: config.MAX_REFERENCES] == [True] * config.MAX_REFERENCES, accepted
    assert accepted[-1] is False, f"превышение лимита {config.MAX_REFERENCES} не отклонено"
    assert len(db.references_for(student_id)) == config.MAX_REFERENCES
    assert len(db.gallery()[student_id]) == config.MAX_REFERENCES


def test_limit_is_per_student(db, seeded):
    for name in ("Иванов Иван Иванович", "Петров Пётр Петрович"):
        student_id = seeded["ids"][name]
        for n in range(config.MAX_REFERENCES):
            assert db.add_reference(student_id, f"{name}_{n}.jpg", vector(n + 1))

    assert db.students_with_references() == 2, "лимит эталонов не должен быть общим на базу"


def test_delete_and_clear_references(db, seeded):
    student_id = seeded["ids"]["Смирнова Екатерина Олеговна"]

    db.add_reference(student_id, "one.jpg", vector())
    row = db.references_for(student_id)[0]
    db.delete_reference(row["id"])

    assert db.references_for(student_id) == []

    db.add_reference(student_id, "two.jpg", vector())
    db.add_reference(student_id, "three.jpg", vector())

    assert db.clear_references(student_id) == 2
    assert db.gallery().get(student_id, []) == []


# --------------------------------------------------------------------------- #
# Настройки
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "value",
    [
        "ИС-21",
        "",
        5,
        0,
        -3,
        True,
        False,
        None,
        [1, 2, 3],
        {"threshold": 0.4, "name": "Математика"},
        [[1, "08:30", "10:00"]],
    ],
)
def test_setting_json_roundtrip(db, value):
    db.set_setting("probe", value)

    assert db.get_setting("probe") == value, f"значение {value!r} исказилось при сохранении"
    assert type(db.get_setting("probe")) is type(value), "тип значения настройки потерялся"


def test_setting_missing_key_default(db):
    assert db.get_setting("нет такого ключа") is None
    assert db.get_setting("нет такого ключа", "шаблон") == "шаблон"


def test_setting_overwrite(db):
    db.set_setting("camera", 0)
    db.set_setting("camera", 2)

    assert db.get_setting("camera") == 2, "set_setting не перезаписал значение"
    assert db.conn.execute("SELECT COUNT(*) AS n FROM settings").fetchone()["n"] == 1


def test_settings_persist_after_reopen(db, isolated_paths):
    db.set_setting("lessons", [[1, "08:30", "10:00"]])
    db.add_student("Иванов Иван Иванович", "ИС-21")

    reopened = Database(isolated_paths["db"])
    try:
        assert reopened.get_setting("lessons") == [[1, "08:30", "10:00"]], (
            "настройки не пережили переоткрытие базы"
        )
        assert len(reopened.students()) == 1, "студенты не пережили переоткрытие базы"
    finally:
        reopened.close()


def test_non_json_setting_value_is_returned_as_text(db):
    db.conn.execute("INSERT INTO settings (key, value) VALUES ('raw', 'не json')")
    db.conn.commit()

    assert db.get_setting("raw") == "не json", "нечитаемое значение должно возвращаться как текст"


# --------------------------------------------------------------------------- #
# fork(): второе соединение видит записи
# --------------------------------------------------------------------------- #


def test_fork_sees_written_data(db, seeded):
    second = db.fork()

    try:
        assert second.path == db.path, "fork открыл не ту же базу"
        assert len(second.students()) == 5, "второе соединение не видит студентов"
        assert second.get_journal(seeded["journal_id"])["subject"] == "Математический анализ"
        assert second.record_count(seeded["journal_id"]) == seeded["marks"]
    finally:
        second.close()


def test_fork_writes_visible_to_original(db, seeded):
    second = db.fork()

    try:
        second.mark(seeded["other_journal_id"], seeded["ids"]["Иванов Иван Иванович"],
                    seeded["days"][0], config.STATUS_LATE, "09:05:00")
        mark = db.get_mark(seeded["other_journal_id"], seeded["ids"]["Иванов Иван Иванович"],
                           seeded["days"][0])
        assert mark is not None and mark["status"] == config.STATUS_LATE, (
            "запись из fork не видна в основном соединении"
        )
    finally:
        second.close()


def test_fork_does_not_recreate_schema(db, seeded):
    """fork использует готовое соединение: повторная миграция не должна ронять базу."""

    second = db.fork()
    try:
        assert second.journal_count() == 3
    finally:
        second.close()

    assert db.journal_count() == 3, "fork повредил журналы"


# --------------------------------------------------------------------------- #
# Путь базы разрешается при вызове (исторический баг с config.DB_PATH в сигнатуре)
# --------------------------------------------------------------------------- #


def test_database_resolves_db_path_at_call_time(tmp_path, monkeypatch):
    from attendance_app import config as app_config

    target = tmp_path / "elsewhere" / "attendance.db"
    monkeypatch.setattr(app_config, "DB_PATH", target, raising=False)

    fresh = Database()

    try:
        assert fresh.path == target, f"Database открыла {fresh.path}, а не config.DB_PATH"
        assert target.is_file(), "файл базы не создан по подменённому пути"
        assert fresh.add_student("Иванов Иван Иванович", "ИС-21")
    finally:
        fresh.close()
