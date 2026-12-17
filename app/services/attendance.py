"""Журнал посещаемости: классификация прохода и upsert по UNIQUE.

Правила зафиксированы договорённостью 10.11.2026 (требования №4, №5, №7):

 - раньше начала пары                  -> PRESENT, delay_minutes NULL
 - ровно в начало и позже, но раньше
   конца пары                          -> LATE, delay_minutes >= 0
   (ровно в начало = LATE с 0 минутами - согласовано явно)
 - не раньше конца пары                -> НЕ записываем, студент остаётся ABSENT
 - при повторной доставке побеждает
   САМОЕ РАННЕЕ время входа            -> позднее событие не перебивает раннее
 - запись с is_manually_edited=true    -> автоматическое событие её не трогает

Логика отделена от HTTP сознательно: тот же register() вызывается и из
эндпоинта-приёмника, и из будущей Celery-задачи, и из тестов.
"""

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.services import storage
from app.services.lessons import (
    LessonNotFound,
    get_lesson,
    get_lesson_for_teacher,
)
from app.services.students import (
    InvalidGroupNumber,
    StudentNotFound,
    get as get_student,
    validate_group_number,
)
from db.enums import AttendanceStatus, DetectionReason
from db.models import (
    AttendanceRecord,
    Discipline,
    Lesson,
    Student,
    UnknownDetection,
)

# LessonNotFound и get_lesson импортируются из app/services/lessons.py.
# Держать здесь свои копии нельзя: два класса с одним именем - это случай,
# когда `except LessonNotFound` в эндпоинте не ловит исключение, брошенное
# другим модулем, и админ получает 500 вместо 404.


class InactiveStudent(Exception):
    def __init__(self, student_id: int) -> None:
        super().__init__(f"student {student_id} is not active")
        self.student_id = student_id


class InvalidFrameKey(Exception):
    """Ключ кадра не соответствует контракту frames/<lesson_id>/<uuid4>.jpg.

    Отдельно от FrameMissing: это ошибка контракта на стороне CV-процесса,
    а не отсутствующий файл. Различать важно: «кадра нет» обычно значит
    гонку (файл ещё не дописан), а неверный формат - сломанный код.
    """

    def __init__(self, key: str) -> None:
        super().__init__(
            f"frame_object_key {key!r} does not match the required format "
            "frames/<lesson_id>/<uuid4>.jpg"
        )
        self.key = key


class FrameMissing(Exception):
    def __init__(self, key: str) -> None:
        super().__init__(f"frame object {key} not found in storage")
        self.key = key


# Исходы обработки события - машиночитаемые константы. CV-процесс и фронтенд
# обязаны отличать «записали» от «проигнорировали по правилу» без разбора
# текста сообщения: текст меняет формулировку, константа - нет.
OUTCOME_RECORDED = "recorded"  # создали запись или обновили её более ранним входом
OUTCOME_KEPT_EARLIER_ENTRY = "kept_earlier_entry"
OUTCOME_KEPT_MANUAL_EDIT = "kept_manual_edit"
OUTCOME_IGNORED_AFTER_END = "ignored_after_lesson_end"


def _as_aware(value: datetime) -> datetime:
    """Naive-время трактуем как UTC.

    Pydantic пропустит naive-значения от кривого клиента; сравнение naive с
    aware бросило бы TypeError уже в арифметике, а молча неверный знак
    разницы дал бы неправильное опоздание в журнале.
    """
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def lesson_bounds(
    lesson: Lesson, *, tz: timezone | None, end: bool = False
) -> datetime:
    """Граница пары (начало или конец) как aware-время в заданной зоне.

    Зона передаётся, а не фиксируется: расписание хранит naive Date/Time без
    зоны (открытый вопрос раздела 9 плана), и «во сколько началась пара» имеет смысл
    только относительно того времени, с которым сравниваем.
    """
    return datetime.combine(
        lesson.lesson_date,
        lesson.end_time if end else lesson.start_time,
        tzinfo=tz,
    )


def delay_minutes_from(captured_at: datetime, start_dt: datetime) -> int:
    """Минуты опоздания от начала пары: округление вверх, не меньше нуля.

    Единственный источник формулы: ею пользуются и приёмник событий
    (classify), и ручная правка. Две копии формулы - способ получить журнал,
    где за один и тот же вход автоматика посчитала 45 минут, а правка
    преподавателя - 44.
    """
    return max(0, math.ceil((captured_at - start_dt).total_seconds() / 60))


def classify(
    captured_at: datetime,
    lesson_start: time,
    lesson_end: time,
    lesson_date: date,
) -> tuple[AttendanceStatus, int | None] | None:
    """Статус и минуты опоздания. None - «событие не записываем».

    ДАТА границы берётся из lesson_date, а не из captured_at.date(): событие
    может прийти с другим днём (пересланное вчера, сбитые часы CV-процесса),
    и раньше мы сравнивали его с границами этого же другого дня, то есть не с
    той парой. Авторитет у расписания.

    Зона - из приходящего времени: расписание хранит naive Time/Date без зоны
    (вопрос вынесен в §9 плана).
    """
    captured_at = _as_aware(captured_at)
    start_dt = datetime.combine(lesson_date, lesson_start, tzinfo=captured_at.tzinfo)
    end_dt = datetime.combine(lesson_date, lesson_end, tzinfo=captured_at.tzinfo)

    if captured_at >= end_dt:
        # Вход после конца пары: по правилу 10.11.2026 такой студент на эту
        # пару не приходил. Строка с LATE на сотни минут исказила бы журнал.
        return None

    delta_seconds = (captured_at - start_dt).total_seconds()
    if delta_seconds < 0:
        return AttendanceStatus.PRESENT, None

    # delta == 0 (ровно в начало) - LATE с 0 минутами. Действующий CHECK
    # (delay_minutes >= 0 и LATE <=> NOT NULL) это допускает, схема не меняется.
    return AttendanceStatus.LATE, delay_minutes_from(captured_at, start_dt)


async def _reload_record(
    session: AsyncSession,
    *,
    record_id: int | None = None,
    student_id: int | None = None,
    lesson_id: int | None = None,
) -> AttendanceRecord:
    """Перечитывает запись из базы, а не из identity map.

    Это не перестраховка, а исправление реальной ошибки. get_student() тянет
    attendance_records через lazy="selectin" и кладёт их в identity map
    session'а. После ON CONFLICT DO UPDATE обычный session.get()/select()
    вернул бы ЗАКЭШИРОВАННЫЙ объект со СТАРЫМИ значениями: сессия у нас с
    expire_on_commit=False, поэтому commit ничего не инвалидирует. Наружу
    уходил ответ, не соответствующий базе (именно так себя и проявлял
    «красный» тест: статус оставался LATE 5, хотя в строке было записано
    другое). populate_existing заставляет выполнить реальный SELECT.
    """
    stmt = select(AttendanceRecord).execution_options(populate_existing=True)
    if record_id is not None:
        stmt = stmt.where(AttendanceRecord.id == record_id)
    else:
        stmt = stmt.where(
            AttendanceRecord.student_id == student_id,
            AttendanceRecord.lesson_id == lesson_id,
        )
    return (await session.execute(stmt)).scalar_one()


async def register(
    session: AsyncSession,
    *,
    lesson_id: int,
    student_id: int,
    captured_at: datetime,
    frame_object_key: str,
    check_frame: bool = True,
) -> tuple[AttendanceRecord | None, str, Lesson]:
    """Приём события распознавания: upsert по (student_id, lesson_id).

    Порядок проверок: сначала данные (студент, пара), затем формат ключа, и
    только потом обращение к хранилищу. Данные - раньше не из экономии: если
    проверить кадр до пары, то запрос с несуществующей парой и чужим ключом
    получил бы 422 вместо честного 404, и CV-процесс искал бы проблему не там.
    Формат ключа держим перед сетевым вызовом - он дешёвый и отсеивает
    сломанный код клиента без похода в бакет.

    check_frame=False - для тестов логики без хранилища; в эндпоинте всегда True.
    Возвращает (запись | None, исход, пара); None - событие отброшено по правилу.
    """
    student = await get_student(session, student_id)
    if not student.is_active:
        raise InactiveStudent(student_id)

    lesson = await get_lesson(session, lesson_id)

    if check_frame:
        # Формат проверяем до обращения к хранилищу: мусорный ключ - ошибка
        # контракта CV-процесса, и отвечать на неё «кадра нет» было бы неверно.
        if not storage.is_frame_key(frame_object_key):
            raise InvalidFrameKey(frame_object_key)
        settings = get_settings()
        if not await storage.object_exists(settings.s3_bucket_frames, frame_object_key):
            raise FrameMissing(frame_object_key)

    captured_at = _as_aware(captured_at)

    verdict = classify(captured_at, lesson.start_time, lesson.end_time, lesson.lesson_date)
    if verdict is None:
        # Кадр остаётся в бакете, строки нет: по этой паре студент ABSENT.
        return None, OUTCOME_IGNORED_AFTER_END, lesson

    status, delay = verdict

    # Ключ кадра пишем и при вставке, и при обновлении: строка обязана
    # хранить доказательство ТОГО входа, который в ней засчитан. Иначе после
    # перезаписи более ранним событием в журнале остался бы адрес снимка от
    # более позднего прохода - ровно та рассинхронизация, из-за которой след
    # бесполезен при разборе спорной отметки.
    #
    # Условия обновления:
    #   entry_time IS NULL OR ...          - строка ABSENT от закрытия пары
    #                                       обязана уступить реальному событию
    #                                       (NULL > X даёт NULL, а не True);
    #   entry_time > captured_at           - «побеждает ранний вход»: обновляем
    #                                       только если новый проход РАНЬШЕ
    #                                       записанного;
    #   is_manually_edited = FALSE        - защиту ручной правки (требование №7)
    #                                       ставим сюда же, через AND: правка
    #                                       преподавателя важнее любого кадра,
    #                                       даже более раннего.
    # Когда условие не выполнено, Postgres даёт INSERT 0 0 - строк нет, и это
    # осмысленный исход, а не ошибка (ветка ниже).
    stmt = (
        pg_insert(AttendanceRecord)
        .values(
            student_id=student_id,
            lesson_id=lesson_id,
            entry_time=captured_at,
            status=status,
            delay_minutes=delay,
            frame_object_key=frame_object_key,
            is_manually_edited=False,
            edited_at=None,
        )
        .on_conflict_do_update(
            index_elements=["student_id", "lesson_id"],
            set_={
                "entry_time": captured_at,
                "status": status,
                "delay_minutes": delay,
                "frame_object_key": frame_object_key,
            },
            where=(
                AttendanceRecord.is_manually_edited.is_(False)
                & (
                    # Работает самое РАННЕЕ время входа. entry_time IS NULL -
                    # это строка ABSENT от закрытия пары: она обязана
                    # уступить, иначе запаздывающее распознавание (событие
                    # пришло в 10:05 по пару, закончившуюся в 10:00) было бы
                    # потеряно, потому что NULL > captured_at даёт NULL, а
                    # не True. Раннее событие всегда важнее догадки.
                    AttendanceRecord.entry_time.is_(None)
                    | (AttendanceRecord.entry_time > captured_at)
                )
            ),
        )
        # id затронутой строки. Признак «вставлено vs обновлено» (xmax = 0)
        # здесь не нужен: по контракту оба случая - это recorded, а различие
        # «создали или оставили как было» даёт ноль затронутых строк.
        .returning(AttendanceRecord.id)
    )

    row = (await session.execute(stmt)).first()

    if row is not None:
        # Строка вставлена или обновлена более ранним входом - оба случая
        # означают «данные записи изменились нашим событием».
        await session.commit()
        record = await _reload_record(session, record_id=row[0])
        return record, OUTCOME_RECORDED, lesson

    # Строк не затронуто. Причина одна из двух, и для CV-процесса они значат
    # разное, поэтому различаем их по флагу уже существующей записи.
    record = await _reload_record(
        session, student_id=student_id, lesson_id=lesson_id
    )
    outcome = (
        OUTCOME_KEPT_MANUAL_EDIT
        if record.is_manually_edited
        else OUTCOME_KEPT_EARLIER_ENTRY
    )
    await session.commit()
    return record, outcome, lesson


@dataclass(frozen=True)
class ClosureReport:
    """Итог закрытия пары. Возвращаем числа, а не текст: по ним фронт
    показывает «проставлено N отсутствий», а тесты проверяют суть."""

    lesson_id: int
    group_number: str
    absent_created: int
    already_recorded: int
    closed_at: datetime
    # True, если закрытие уже было (повторное нажатие кнопки или гонка с
    # планировщиком). Не ошибка: операция идемпотентна.
    was_already_closed: bool


async def close_lesson(
    session: AsyncSession,
    lesson_id: int,
    *,
    teacher_id: int,
    now: datetime | None = None,
) -> ClosureReport:
    """Завершение пары: всем активным студентам группы без строки - ABSENT.

    Одна функция на оба сценария - кнопка «завершить пару» и планировщик,
    поэтому «закрыл руками» и «закрылось само» не могут разойтись.

    Идемпотентность держится на двух опорах: LEFT JOIN отбрасывает студентов,
    у которых строка уже есть, а ON CONFLICT DO NOTHING прикрывает зазор между
    чтением и вставкой (одновременно могли прийти событие с камеры и второй
    вызов закрытия).

    Существующие строки НЕ меняются: закрытие только добавляет отсутствующее.
    Поэтому случайное раннее нажатие кнопки лечится само - студент, помеченный
    ABSENT, а потом замеченный камерой, перезапишет свою строку на PRESENT/LATE
    (для этого в upsert нужна ветка entry_time IS NULL, см. register).

    teacher_id обязателен: без него кнопка закрывала бы чужую пару. Планировщик
    вызывает функцию с учителем пары (см. close_overdue_lessons) - он не
    «пользователь» и проверять ему нечего.
    """
    lesson = await get_lesson_for_teacher(session, lesson_id, teacher_id)
    closed_at = now or datetime.now(timezone.utc)

    missing_ids = (
        (
            await session.execute(
                select(Student.id)
                .outerjoin(
                    AttendanceRecord,
                    (AttendanceRecord.student_id == Student.id)
                    & (AttendanceRecord.lesson_id == lesson_id),
                )
                .where(
                    Student.group_number == lesson.group_number,
                    # Отчисленные в журнал не попадают: их отсутствие - не
                    # прогул, и требование №6 запрещает их учитывать.
                    Student.is_active.is_(True),
                    AttendanceRecord.id.is_(None),
                )
                .order_by(Student.full_name)
            )
        )
        .scalars()
        .all()
    )

    created = 0
    if missing_ids:
        stmt = (
            pg_insert(AttendanceRecord)
            .values(
                [
                    {
                        "student_id": student_id,
                        "lesson_id": lesson_id,
                        # NULL обязателен: времени входа не было. CHECK
                        # absent_iff_no_entry_time требует ровно этого.
                        "entry_time": None,
                        "status": AttendanceStatus.ABSENT,
                        "delay_minutes": None,
                        # Запись автоматическая: событие камеры или правка
                        # преподавателя могут её перезаписать.
                        "is_manually_edited": False,
                    }
                    for student_id in missing_ids
                ]
            )
            .on_conflict_do_nothing(index_elements=["student_id", "lesson_id"])
        )
        created = (await session.execute(stmt)).rowcount or 0

    # Отдельный запрос вместо len(missing_ids) - честное число: при гонке
    # rowcount меньше, и показывать фронту выдуманное значение нельзя.
    recorded = (
        await session.execute(
            select(func.count())
            .select_from(AttendanceRecord)
            .where(
                AttendanceRecord.lesson_id == lesson_id,
                AttendanceRecord.status != AttendanceStatus.ABSENT,
            )
        )
    ).scalar_one()

    result = await session.execute(
        update(Lesson)
        .where(Lesson.id == lesson_id, Lesson.closed_at.is_(None))
        .values(closed_at=closed_at)
    )
    was_already_closed = result.rowcount == 0

    await session.commit()

    return ClosureReport(
        lesson_id=lesson_id,
        group_number=lesson.group_number,
        absent_created=created,
        already_recorded=recorded,
        closed_at=closed_at,
        was_already_closed=was_already_closed,
    )


async def close_overdue_lessons(
    session: AsyncSession, *, now: datetime | None = None
) -> int:
    """Закрыть все истёкшие незакрытые пары. Возвращает число закрытых.

    Отбор в два шага специально: SQL отсекает по ДНЕВУ (индексируемо и дёшево),
    а точную границу по минутам считает Python той же lesson_bounds(end=True),
    что и весь остальной контур (classify, ручная правка). Держать правило
    конца пары в одном месте важнее, чем выиграть один round-trip.
    """
    now = now or datetime.now(timezone.utc)

    # teacher_id достаётся из дисциплины пары: close_lesson требует его как
    # проверку владельца, но планировщик - не пользователь, и проверять ему
    # нечего. Это проводка данных, а не авторизация.
    candidates = (
        (
            await session.execute(
                select(Lesson, Discipline.teacher_id)
                .join(Discipline, Discipline.id == Lesson.discipline_id)
                .where(Lesson.closed_at.is_(None))
                .where(Lesson.lesson_date <= now.date())
                .order_by(Lesson.lesson_date, Lesson.start_time, Lesson.id)
            )
        )
        .all()
    )

    closed = 0
    for lesson, owner_id in candidates:
        if lesson_bounds(lesson, tz=now.tzinfo, end=True) > now:
            continue
        await close_lesson(session, lesson.id, teacher_id=owner_id, now=now)
        closed += 1
    return closed


class RecordNotFound(Exception):
    def __init__(self, record_id: int) -> None:
        super().__init__(f"attendance record {record_id} not found")
        self.record_id = record_id


class EntryTimeNotAllowed(Exception):
    """Время входа противоречит статусу или выпало из суток пары.

    Три случая, и все три - защита от данных, которые журнал показывать не
    может:
      - время без статуса PRESENT/LATE (обратная сторона CHECK
        absent_iff_no_entry_time: у ABSENT времени входа быть не может);
      - время в другой календарный день, чем пара: CHECK на окно пары в БД
        нет, поэтому граница живёт здесь.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)


def normalize_manual_entry(
    lesson: Lesson, status: AttendanceStatus, entry_time: datetime | None
) -> tuple[datetime | None, int | None]:
    """Приводит ручную отметку к виду, который примет схема.

    Единая точка для создания и правки: два набора правил неизбежно
    разъезжаются, а здесь каждое правило защищает конкретный CHECK.

    Возвращает (entry_time, delay_minutes).
    """
    if status is AttendanceStatus.ABSENT:
        # CHECK (status='ABSENT') = (entry_time IS NULL) требует ровно этого;
        # молча проглотить присланное время было бы хуже отказа, а оставить
        # его - сломать констрейнт на коммите.
        return None, None

    if entry_time is None:
        raise EntryTimeNotAllowed("entry_time is required for PRESENT and LATE")

    entry_time = _as_aware(entry_time)
    if entry_time.date() != lesson.lesson_date:
        raise EntryTimeNotAllowed(
            f"entry_time {entry_time:%Y-%m-%d %H:%M} is on a different day "
            f"than lesson {lesson.lesson_date}"
        )

    start_dt = lesson_bounds(lesson, tz=entry_time.tzinfo)

    # Время ПОСЛЕ конца пары здесь разрешено намеренно: правило «не позже
    # конца пары» ограничивает автоматику, а ручная правка существует именно
    # для исключений из него (форс-мажор, сбой камеры, опоздание, которое
    # преподаватель решил засчитать).
    #
    # PRESENT обязан остаться с delay = NULL независимо от присланного
    # времени: CHECK late_iff_delay_present требует, чтобы задержка жила
    # ровно у LATE. Преподаватель, проставивший «присутствовал» с временем
    # после начала, сознательно не считает это опозданием - переспорить его
    # формулой было бы неправильно.
    delay = (
        None
        if status is AttendanceStatus.PRESENT
        else delay_minutes_from(entry_time, start_dt)
    )
    return entry_time, delay


class StudentNotInLessonGroup(Exception):
    def __init__(self, student_id: int, lesson_group: str, student_group: str) -> None:
        super().__init__(
            f"student {student_id} is in group {student_group!r}, lesson group "
            f"is {lesson_group!r}"
        )


async def _load_record_for_edit(
    session: AsyncSession, *, record_id: int | None = None,
    lesson_id: int | None = None, student_id: int | None = None,
) -> AttendanceRecord | None:
    """Запись для ручной правки - из базы, а не из identity map.

    Тот же питфол, что и в _reload_record: get_student() тянет
    attendance_records через lazy="selectin" и кладёт их в identity map, а
    сессия с expire_on_commit=False не сбрасывает значения после commit.
    Обычный get()/select() мог вернуть объект с устаревшими status и
    delay_minutes, и правка записала бы поверх них только изменённые поля -
    то есть журнал получил бы смесь старого и нового.
    """
    stmt = select(AttendanceRecord).execution_options(populate_existing=True)
    if record_id is not None:
        stmt = stmt.where(AttendanceRecord.id == record_id)
    else:
        stmt = stmt.where(
            AttendanceRecord.lesson_id == lesson_id,
            AttendanceRecord.student_id == student_id,
        )
    return (await session.execute(stmt)).scalar_one_or_none()


async def update_record(
    session: AsyncSession,
    record_id: int,
    *,
    status: AttendanceStatus,
    entry_time: datetime | None,
    teacher_id: int,
) -> tuple[AttendanceRecord, int | None, datetime]:
    """Ручная правка записи (требование №7).

    Возвращает (запись, минуты опоздания, момент правки).

    Что здесь происходит и почему именно так:

    1. delay_minutes пересчитывается сервером той же формулой, что и в
       classify(). Принимать его от клиента означало бы разрешить журнал,
       где время и опоздание противоречат друг другу.

    2. is_manually_edited ставится в True и больше никогда не сбрасывается.
       Именно этот флаг upsert использует, чтобы автоматика не перетирала
       решение преподавателя (см. register), поэтому снять его мог бы только
       другой преподаватель - а различия между ними система пока не знает
       (вход есть, но разграничения прав между преподавателями ещё нет -
       часть требования №11; колонку edited_by добавлять пока нечем).

    3. Ключ кадра при правке снимается. Он был доказательством АВТОМАТИЧЕСКОГО
       входа; после того как отметку изменил человек, прежний кадр больше не
       относится к записи, и оставлять его - способ показать преподавателю
       «вот подтверждение», которого он сам же и отверг.

    4. Право на эту пару проверяется здесь же (часть требования №11): запись
       принадлежит паре, пара - дисциплине, дисциплина - преподавателю. Чужая
       запись отдаётся как RecordNotFound - тем же кодом, что и несуществующая,
       чтобы PATCH не стал перебором идентификаторов чужих журналов.
    """
    record = await _load_record_for_edit(session, record_id=record_id)
    if record is None:
        raise RecordNotFound(record_id)

    lesson = await get_lesson_for_teacher(session, record.lesson_id, teacher_id)
    entry_time, delay = normalize_manual_entry(lesson, status, entry_time)
    edited_at = datetime.now(timezone.utc)

    record.status = status
    record.entry_time = entry_time
    record.delay_minutes = delay
    record.frame_object_key = None
    record.is_manually_edited = True
    record.edited_at = edited_at

    await session.commit()
    await session.refresh(record)
    return record, delay, edited_at


async def set_manual_record(
    session: AsyncSession,
    lesson_id: int,
    student_id: int,
    *,
    status: AttendanceStatus,
    entry_time: datetime | None,
    teacher_id: int,
) -> tuple[AttendanceRecord, int | None, datetime]:
    """Поставить отметку вручную: создать или перезаписать (требование №7).

    Нужна именно эта операция, а не только правка по record_id: до закрытия
    пары у непрошедшего студента записи нет, и править по идентификатору
    нечего - в журнале он висит как «Не отмечен». Требование №7 говорит
    «добавление/редактирование», и здесь закрыты обе ветки.

    Ключ (student_id, lesson_id) тот же, что у UNIQUE и у upsert автоматики,
    поэтому «создать» и «перезаписать» - одна операция, а не две, и дубль
    невозможен в принципе.

    Отметку можно поставить и на закрытую пару: спорные ситуации чаще всего
    возникают именно после закрытия.

    teacher_id проверяет владелца пары: без него POST создавал отметку в
    чужом журнале по одному только lesson_id.
    """
    lesson = await get_lesson_for_teacher(session, lesson_id, teacher_id)

    # get_student бросает StudentNotFound - тот же класс и тот же текст, что
    # и в приёмнике событий; своя проверка через session.get() дала бы
    # расхождение в формулировках 404 для одного и того же случая.
    student = await get_student(session, student_id)

    # Студент чужой группы - единственное, что здесь действительно стоит
    # отвергнуть: журнал пары строится по группе, и отметка «не из этой
    # оперы» потом выглядела бы как данные, которых не может быть.
    if student.group_number != lesson.group_number:
        raise StudentNotInLessonGroup(student_id, lesson.group_number, student.group_number)

    entry_time, delay = normalize_manual_entry(lesson, status, entry_time)
    edited_at = datetime.now(timezone.utc)

    record = await _load_record_for_edit(
        session, lesson_id=lesson_id, student_id=student_id
    )

    if record is None:
        record = AttendanceRecord(
            student_id=student_id,
            lesson_id=lesson_id,
            entry_time=entry_time,
            status=status,
            delay_minutes=delay,
            # Кадра у ручной отметки нет по определению: его некому было
            # сделать. CHECK frame_key_requires_entry это и сторожит.
            frame_object_key=None,
            is_manually_edited=True,
            edited_at=edited_at,
        )
        session.add(record)
    else:
        record.status = status
        record.entry_time = entry_time
        record.delay_minutes = delay
        record.frame_object_key = None
        record.is_manually_edited = True
        record.edited_at = edited_at

    await session.commit()
    await session.refresh(record)
    return record, delay, edited_at


async def register_unknown(
    session: AsyncSession,
    *,
    lesson_id: int,
    captured_at: datetime,
    frame_object_key: str,
    reason: str,
    confidence: Decimal | None = None,
) -> tuple[int | None, bool]:
    """Принять кадр с лицом, который не удалось опознан.

    Возвращает (id, created). created=False означает, что такой кадр уже был
    принят ранее - повторная доставка после сетевого сбоя не создаёт дубль, а
    удвоение знаменателя метрики точности исказило бы её сильнее, чем потеря
    одного события.

    Проверки кадра повторяют register() дословно (формат -> существование
    объекта), потому что иначе два входа отвечают на одну и ту же поломку
    CV-процесса разными кодами, и исполнителю придётся разбирать логи.

    Здесь НЕТ проверки студента: опознанного человека нет, и это смысл записи.
    Временного окна тоже нет: лицо, замеченное после конца пары, всё ещё
    событие, которое CV-процесс хотел обработать, и для метрик оно нужно.
    """
    lesson = await get_lesson(session, lesson_id)

    if not storage.is_frame_key(frame_object_key):
        raise InvalidFrameKey(frame_object_key)

    settings = get_settings()
    if not await storage.object_exists(settings.s3_bucket_frames, frame_object_key):
        raise FrameMissing(frame_object_key)

    stmt = (
        pg_insert(UnknownDetection)
        .values(
            lesson_id=lesson.id,
            captured_at=_as_aware(captured_at),
            frame_object_key=frame_object_key,
            reason=reason,
            confidence=confidence,
        )
        .on_conflict_do_nothing(index_elements=["lesson_id", "frame_object_key"])
        .returning(UnknownDetection.id)
    )
    inserted = (await session.execute(stmt)).scalar()

    if inserted is not None:
        await session.commit()
        return inserted, True

    # Конфликт: кадр уже в журнале пропусков. Достаём его id, чтобы ответ был
    # одинаковой формы в обеих ветках.
    existing = await session.scalar(
        select(UnknownDetection.id).where(
            UnknownDetection.lesson_id == lesson_id,
            UnknownDetection.frame_object_key == frame_object_key,
        )
    )
    await session.rollback()
    return existing, False


async def list_unknown(
    session: AsyncSession,
    *,
    teacher_id: int,
    lesson_id: int | None = None,
    reason: str | None = None,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[UnknownDetection], int]:
    """Журнал пропусков: сколько лиц не опознано и почему.

    Без этого списка метрика точности остаётся unverifiable: AC требует
    пометку о нераспознанном кадре, и эта пометка должна быть где-то видна.

    Ограничено владелцем по той же причине, что и журнал: пропуск относится к
    конкретной паре, а без фильтра по преподавателю список показывал бы чужие
    кадры и их метрики.
    """
    # base и count_stmt начинаются с одинакового JOIN и одинакового условия по
    # владелцу: total и страницы должны считать один и тот же набор, иначе
    # пагинация расходится с итогом (тот же класс ошибки, что с COUNT в
    # list_lessons).
    base = (
        select(UnknownDetection)
        .join(Lesson, Lesson.id == UnknownDetection.lesson_id)
        .join(Discipline, Discipline.id == Lesson.discipline_id)
        .where(Discipline.teacher_id == teacher_id)
    )
    count_stmt = (
        select(func.count())
        .select_from(UnknownDetection)
        .join(Lesson, Lesson.id == UnknownDetection.lesson_id)
        .join(Discipline, Discipline.id == Lesson.discipline_id)
        .where(Discipline.teacher_id == teacher_id)
    )

    conditions = []
    if lesson_id is not None:
        conditions.append(UnknownDetection.lesson_id == lesson_id)
    if reason is not None:
        conditions.append(UnknownDetection.reason == reason)
    for condition in conditions:
        base = base.where(condition)
        count_stmt = count_stmt.where(condition)

    total = (await session.execute(count_stmt)).scalar_one()
    stmt = (
        base.order_by(UnknownDetection.captured_at.desc(), UnknownDetection.id.desc())
        .offset(offset)
        .limit(limit)
    )
    items = list((await session.execute(stmt)).scalars().all())
    return items, total


async def unknown_stats(
    session: AsyncSession, *, teacher_id: int, lesson_id: int | None = None
) -> dict[str, int]:
    """Пропуски по причинам одной выдачей - для экрана метрик, а не списка.

    Считается запросом, а не на фронте: страница точности не должна тянуть
    все кадры, чтобы показать четыре числа.

    Владелец так же обязателен, как в списке: иначе счётчик чужих пропусков
    утёк бы наружу одним числом.
    """
    stmt = (
        select(UnknownDetection.reason, func.count())
        .join(Lesson, Lesson.id == UnknownDetection.lesson_id)
        .join(Discipline, Discipline.id == Lesson.discipline_id)
        .where(Discipline.teacher_id == teacher_id)
        .group_by(UnknownDetection.reason)
    )
    if lesson_id is not None:
        stmt = stmt.where(UnknownDetection.lesson_id == lesson_id)

    rows = (await session.execute(stmt)).all()
    # Нули для причин, которых нет: фронт не должен различать «0» и «нет поля».
    stats = {reason: 0 for reason in DetectionReason.values()}
    for reason, count in rows:
        stats[reason] = count
    stats["total"] = sum(stats.values())
    return stats


MAX_REPORT_LESSONS = 200


class ReportRangeTooWide(Exception):
    """В выбранном окне слишком много пар.

    Ограничение нужно, потому что обязательность дат сама по себе ширину не
    ограничивает: запрос 2000..2099 физически возможен и вернул бы матрицу на
    всю базу в одном ответе. Молча урезать выборку нельзя (фронт показал бы
    неполный отчёт как полный), поэтому - явный отказ с числом.
    """

    def __init__(self, lessons: int, limit: int) -> None:
        super().__init__(
            f"the period contains more than {limit} lessons; narrow the date "
            f"range (at least {lessons} pairs match)"
        )


async def report_for_group(
    session: AsyncSession,
    *,
    group_number: str,
    date_from: date,
    date_to: date,
    teacher_id: int,
    discipline_id: int | None = None,
) -> tuple[list[tuple[Lesson, str | None]], list[tuple[Student, dict[int, AttendanceRecord]]]]:
    """Отчёт «пары × студенты» за период - двумя запросами, не шестьюдесятью.

    Строки берутся из ЖУРНАЛА, а не из текущего состава группы (решение от
    19.11.2026): студент, переведённый в другую группу после закрытия пары,
    остаётся в старых парах, иначе сданная история исчезала бы из отчёта при
    каждом переводе. Фактическая группа студента возвращается как есть - по
    расхождению с запрошенной фронт видит «переведён» без отдельного флага.

    Возвращает (пары с именами дисциплин, строки), где строка - (студент,
    {lesson_id: запись}).

    Реализация - ДВА запроса на весь отчёт:
      1. пары с именем дисциплины (JOIN) и limit = MAX+1 - так проверка
         «слишком широко» не стоит отдельного COUNT, и имена дисциплин не
         требуют третьего round-trip;
      2. ВСЕ записи периода вторым запросом (JOIN Student). Именно ради этого
         эндпоинт и появился: обход по /journal стоит один запрос на пару,
         семестр = 60+ запросов, и параллельность их не ускоряет (uvicorn один,
         запросы сериализуются на БД - замерено).

    teacher_id ограничивает выборку владелцем (часть требования №11): без него
    группа была единственным фильтром, и журнал любой группы видел любой
    вошедший преподаватель.
    """
    validate_group_number(group_number)

    conditions = [
        Lesson.group_number == group_number,
        Lesson.lesson_date >= date_from,
        Lesson.lesson_date <= date_to,
        # Владелица пары - дисциплина, поэтому фильтр ложится на неё же JOIN.
        Discipline.teacher_id == teacher_id,
    ]
    if discipline_id is not None:
        conditions.append(Lesson.discipline_id == discipline_id)

    lessons = list(
        (
            await session.execute(
                select(Lesson, Discipline.name)
                .join(Discipline, Discipline.id == Lesson.discipline_id)
                .where(*conditions)
                .order_by(Lesson.lesson_date, Lesson.start_time, Lesson.id)
                .limit(MAX_REPORT_LESSONS + 1)
            )
        )
        .all()
    )
    if len(lessons) > MAX_REPORT_LESSONS:
        raise ReportRangeTooWide(len(lessons), MAX_REPORT_LESSONS)

    if not lessons:
        return [], []

    lesson_rows = [(row[0], row[1]) for row in lessons]
    lesson_ids = [lesson.id for lesson, _ in lesson_rows]

    rows = await session.execute(
        select(AttendanceRecord, Student)
        .join(Student, Student.id == AttendanceRecord.student_id)
        .where(AttendanceRecord.lesson_id.in_(lesson_ids))
        # Порядок строк детерминирован по ФИО: без этого список студентов
        # переставлялся бы между запросами (entry_time у всех ABSENT одинаков -
        # NULL, и по нему порядок не фиксируется).
        .order_by(Student.full_name, Student.id, AttendanceRecord.lesson_id)
    )

    # student_id -> (Student, {lesson_id: record})
    grouped: dict[int, tuple[Student, dict[int, AttendanceRecord]]] = {}
    for record, student in rows.all():
        entry = grouped.setdefault(student.id, (student, {}))
        # При гонке записи одной пары быть не может (UNIQUE student+lesson),
        # но перезапись не повредила бы: ключ полный.
        entry[1][record.lesson_id] = record

    return lesson_rows, list(grouped.values())


async def journal_for_lesson(
    session: AsyncSession, lesson_id: int, *, teacher_id: int
) -> tuple[Lesson, str, list[tuple[AttendanceRecord, Student]]]:
    """Журнал пары одним запросом: пара, дисциплина, записи со студентами.

    Раньше здесь был N+1 (студент на каждую запись) - на группе из 30 человек
    это 30 лишних round-trip на каждую выдачу журнала.

    Состав журнала - записи пары. До того как ABSENT стал записью, «записи
    нет» означало «не пришёл»; теперь отсутствие студента выражено строкой,
    и журнал показывает группу целиком, только если пара закрыта.

    teacher_id обязателен: /journal принимает произвольный lesson_id, и без
    проверки владелца один преподаватель читал бы журнал чужой пары (404 на
    чужую пару - тот же код, что и на несуществующую, чтобы эндпоинт не стал
    счётчиком чужих журналов).
    """
    lesson = await get_lesson_for_teacher(session, lesson_id, teacher_id)

    discipline_name = (
        await session.execute(
            select(Discipline.name).where(Discipline.id == lesson.discipline_id)
        )
    ).scalar_one()

    # Вторичная сортировка по full_name обязана: entry_time одинаков у всех
    # ABSENT (там NULL), и без неё порядок строк плавал бы от прогона к прогону.
    result = await session.execute(
        select(AttendanceRecord, Student)
        .join(Student, Student.id == AttendanceRecord.student_id)
        .where(AttendanceRecord.lesson_id == lesson_id)
        .order_by(AttendanceRecord.entry_time, Student.full_name)
    )
    pairs = [(row[0], row[1]) for row in result.all()]
    return lesson, discipline_name, pairs
