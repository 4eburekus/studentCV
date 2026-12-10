# studentCV

Система автоматизированного учёта посещаемости через распознавание лиц. Backend (FastAPI + PostgreSQL + S3-хранилище) и инфраструктура живут в Docker; распознавание лиц — нативный процесс Windows (GPU, камера).

# Быстрый старт

## Что нужно на машине
Docker Desktop, Python 3.10+ (в контейнере), Node 18+ (только для фронтенда), NVIDIA GPU с CUDA — для CV-процесса.

## Первый запуск
```
python -m venv .venv                                   # добавление виртуального окружения (для локальных тестов)
.venv\Scripts\Activate.ps1                             # переход в окружение (для локальных тестов)
pip install -r requirements.txt                        # установка зависимостей (для локальных тестов)
cp .env.example .env                                   # и заполнить пароли
docker compose up -d --build                           # db + storage + backend + pgadmin
docker compose run --rm backend alembic upgrade head   # схема БД
docker compose run --rm backend python -m db.seeds     # демо-данные (опционально)
```
Сервис `backend` поднимается вместе с `up -d` (uvicorn с `--reload`, см. `compose.override.yaml`) — отдельно запускать сервер не нужно.

Проверка: `docker compose ps` (все healthy) и `curl http://127.0.0.1:8000/healthz`.

## Фронтенд
```
cd test_frontend
npm install
npm run dev
```
Откроется на http://localhost:5173. CORS для этого адреса настроен (`CORS_ALLOW_ORIGINS` в `app/core/config.py`, по умолчанию включает 5173) — настраивать ничего не нужно.

## Адреса
| Сервис | Адрес |
| --- | --- |
| API | http://127.0.0.1:8000 |
| Swagger / OpenAPI | http://127.0.0.1:8000/docs , /openapi.json |
| PostgreSQL | 127.0.0.1:5433 |
| pgAdmin 4 | http://127.0.0.1:5050 (логин/пароль — в `.env`) |
| S3-хранилище (SeaweedFS) | http://127.0.0.1:8333 |
| Фронтенд (dev) | http://localhost:5173 |

Наружу публикуются только loopback-адреса. В dist-таргете (`compose.dist.yaml`) порты БД сброшены, pgAdmin отсутствует.

# Основные команды

## Сервисы
```
docker compose ps                        # состояние и healthy
docker compose up -d                     # поднять всё
docker compose down                      # остановить (данные остаются)
docker compose down -v                   # ВНИМАНИЕ: удаляет volume и БД, и хранилище
docker compose restart backend
docker compose logs -f backend
docker compose logs -f db storage
docker compose exec db psql -U studentcv -d studentcv
```

## Схема БД
```
docker compose run --rm backend alembic current          # где сейчас схема
docker compose run --rm backend alembic upgrade head     # применить миграции
docker compose run --rm backend alembic downgrade -1     # откатить одну
docker compose run --rm migrate                          # то же отдельным сервисом
```
Новая миграция: `docker compose run --rm backend alembic revision -m "что меняем"` (шаблон в `alembic/script.py.mako`).

## Данные
```
docker compose run --rm backend python -m db.seeds       # идемпотентно, можно повторять
```

## Бэкап и восстановление
Данных ДВА: строки в PostgreSQL и объекты в S3. Ключи фото хранит база, поэтому копии снимаются и восстанавливаются только парой.
```
powershell -ExecutionPolicy Bypass -File scripts\backup.ps1              # база -> ./backups/*.dump
powershell -ExecutionPolicy Bypass -File scripts\backup.ps1 -Keep 5      # оставить 5 копий (по умолчанию 10)
powershell -ExecutionPolicy Bypass -File scripts\backup_storage.ps1      # объекты -> ./backups/storage-<stamp>/
powershell -ExecutionPolicy Bypass -File scripts\restore.ps1             # восстановить (свежий дамп)
powershell -ExecutionPolicy Bypass -File scripts\restore.ps1 -File backups\<имя>.dump
powershell -ExecutionPolicy Bypass -File scripts\restore_storage.ps1     # восстановить объекты
powershell -ExecutionPolicy Bypass -File scripts\restore_storage.ps1 -VerifyOnly   # сверить sha256, не трогая хранилище
powershell -ExecutionPolicy Bypass -File scripts\smoke.ps1               # проверки схемы и правил на живом стенде
```
`pgdata` — volume: данные не переносятся копированием папки, только дампом. Восстановление хранилища раскладывает объекты файлами по бакетам и сверяет sha256 каждого.

## Прочее
```
docker compose exec backend python -m pytest tests -q    # тесты (см. раздел «Тесты»)
```

Сверка БД и бакета — найти эталоны, чей объект пропал, или объекты без строки в базе (`verify_objects` требует активную сессию, поэтому многострочно):
```
docker compose exec -T backend python -c "
import asyncio
from db.session import SessionLocal
from app.services import photos

async def main():
    async with SessionLocal() as s:
        print(await photos.verify_objects(s))

asyncio.run(main())
"
```
Пустой список — расхождений нет. Не путать с `scripts\restore_storage.ps1 -VerifyOnly`: тот сверяет sha256 в дампе с хранилищем, а не строки базы с объектами.

Пересохранять `.env` через PowerShell `Set-Content` нельзя: получается UTF-16, который Docker не читает, и сервисы стартуют с пустыми переменными.

# Эндпоинты

Все `/api/v1/*` требуют заголовок `Authorization`. Сейчас это **заглушка**: проверяется только непустой заголовок, личность преподавателя сервер не знает (требование №11 не закрыто, `AUTH_STUB_ENABLED=true` в dev). В dist-таргете заглушка выключена и приложение без реального входа не стартует.

Полный контракт — `/openapi.json`; он же источник для фронтенда.

## Студенты
| Метод | Путь | Для чего |
| --- | --- | --- |
| POST | `/api/v1/students` | завести студента; 422 на неверный формат группы |
| GET | `/api/v1/students` | список с фильтрами `group`, `q` (ФИО/группа), `is_active`, пагинация `page`/`limit` |
| GET | `/api/v1/students/{id}` | карточка |
| PATCH | `/api/v1/students/{id}` | правка ФИО, группы, активности |
| DELETE | `/api/v1/students/{id}` | **мягкое** удаление (`is_active=false`) — старые журналы не ломаются |

## Фото-эталоны
| Метод | Путь | Для чего |
| --- | --- | --- |
| POST | `/api/v1/students/{id}/photos` | загрузить эталон (multipart, `file`); 415 не jpeg/png, 409 лимит 1–5 |
| GET | `/api/v1/students/{id}/photos` | список + `status: ok / below_minimum`, `min_photos`, `max_photos` |
| GET | `/api/v1/photos/{id}/content` | байты эталона для UI (см. примечание ниже) |
| PUT | `/api/v1/photos/{id}/content` | **заменить** эталон, не выходя за лимит |
| DELETE | `/api/v1/photos/{id}` | удалить строку и объект из бакета |

`photo_url` в ответах — **не ссылка**, а ключ объекта в бакете. Для показа картинки есть `content_path`; `<img src>` к нему не подходит (браузер не прикладывает `Authorization`), фронт грузит байты через `fetch` → blob URL.

## Преподаватели
| Метод | Путь | Для чего |
| --- | --- | --- |
| POST | `/api/v1/teachers` | завести (`full_name`, `login`, `password`); 409 занятый логин |
| GET | `/api/v1/teachers` | список, фильтр `q` |
| GET | `/api/v1/teachers/{id}` | карточка |
| PATCH | `/api/v1/teachers/{id}` | правка ФИО/логина (пароля здесь нет намеренно) |
| PUT | `/api/v1/teachers/{id}/password` | смена пароля отдельной операцией |
| DELETE | `/api/v1/teachers/{id}` | 409, если за преподавателем числятся дисциплины |

`password_hash` не попадает ни в один ответ.

## Дисциплины
| Метод | Путь | Для чего |
| --- | --- | --- |
| POST | `/api/v1/disciplines` | завести (`name`, `teacher_id`); 409 дубликат, 404 нет преподавателя |
| GET | `/api/v1/disciplines` | список, фильтры `teacher_id`, `q`; отдаёт `teacher_name` |
| GET | `/api/v1/disciplines/{id}` | карточка |
| PATCH | `/api/v1/disciplines/{id}` | правка названия/владельца |
| DELETE | `/api/v1/disciplines/{id}` | 409, если у дисциплины есть пары с записями журнала |

## Расписание
| Метод | Путь | Для чего |
| --- | --- | --- |
| GET | `/api/v1/lessons` | пары с фильтром `discipline_id`, `date`, `group_number`, пагинация |
| GET | `/api/v1/lessons/{id}` | одна пара |
| POST | `/api/v1/lessons` | завести пару; 409 слот занят, 422 формат группы или `end_time <= start_time` |
| PATCH | `/api/v1/lessons/{id}` | правка; 409 у закрытой пары (группа/дата/время заморожены, аудитория — можно) |
| DELETE | `/api/v1/lessons/{id}` | 409, если у пары есть записи журнала |

## Посещаемость
| Метод | Путь | Для чего |
| --- | --- | --- |
| POST | `/api/v1/attendance/events` | **вход CV-контура**: событие распознавания -> отметка. 201 запись создана/обновлена; 200 с исходом `kept_earlier_entry`, `kept_manual_edit` или `ignored_after_lesson_end`; 404 нет пары или студента; 409 студент деактивирован; 422 неверный формат ключа кадра ИЛИ кадр не загружен в бакет; 503 хранилище недоступно. Полное поле `outcome` различает исход |
| GET | `/api/v1/attendance/journal?lesson_id=` | журнал одной пары: состав, статусы, `is_manually_edited`, `edited_at`, `frame_object_key`, `closed_at`, `group_number` |
| GET | `/api/v1/attendance/report?group_number=&date_from=&date_to=[&discipline_id=]` | **матрица «пары × студенты» за период одним ответом**: `lessons[]` (колонки, отсортированы), `rows[]` (строки, отсортированы по ФИО) с `cells` — словарём ячеек по id пары. Нужен потому, что `/journal` привязан к одной паре: страница за семестр стоила бы 60+ запросов, а параллельность их не ускоряет (uvicorn один; замерено: 12 пар — 157 мс здесь против 1472 мс обходом). Строки берутся из журнала, поэтому переведённый позже студент остаётся в старых парах (`row.group_number` покажет фактическую группу). Пустая ячейка = отсутствие ключа в `cells`. Все три параметра обязательны; окно шире 200 пар -> 422 (не усечение) |
| POST | `/api/v1/attendance/lessons/{id}/close` | завершить пару: проставить `ABSENT` активным студентам группы без отметки. Идемпотентно; возвращает `absent_created`, `already_recorded`, `was_already_closed` |
| POST | `/api/v1/attendance/records` | ручная отметка по паре и студенту (создаёт запись, если её нет) |
| PATCH | `/api/v1/attendance/records/{id}` | ручная правка существующей отметки |
| POST | `/api/v1/attendance/unknown-events` | **второй вход CV-контура**: кадр с лицом, которое не удалось опознан. Тело: `lesson_id`, `captured_at`, `frame_object_key`, `reason` (`no_match`/`below_threshold`/`multiple_faces`/`low_quality`), необязательная `confidence` (0..1). 201 записан впервые; 200 такой же кадр уже принят (`created: false`, дубль не создаётся); 404 нет пары; 422 неверный формат ключа, кадр не в бакете или неизвестная причина. В журнал посещаемости не попадает |
| GET | `/api/v1/attendance/unknown-events` | журнал пропусков; фильтры `lesson_id`, `reason`, пагинация |
| GET | `/api/v1/attendance/unknown-events/stats` | счётчики по причинам, все причины включая нули — знаменатель метрики точности |

Ручная отметка принимает только `status` и `entry_time`: опоздание считает сервер, время после конца пары разрешено, время в другой день — 422 (см. «Правила посещаемости»).

## Служебные
| Метод | Путь | Для чего |
| --- | --- | --- |
| GET | `/healthz` | без авторизации: состояние БД и бакетов, версия, предупреждения. Единственный маршрут вне `/api/v1` |

# Тесты

## Запуск
Тесты идут против **живого стека** (HTTP на 127.0.0.1:8000), поэтому нужны поднятые сервисы и применённая схема:
```
docker compose up -d
docker compose run --rm backend alembic upgrade head
docker compose exec backend python -m pytest tests -q
```
Отдельно: `... python -m pytest tests/unit -q` (чистая логика, без сети) или конкретный файл.

## Что покрыто
| Файл | Прогонов | Что проверяет |
| --- | --- | --- |
| `tests/unit/test_attendance_delay.py` | 16 | классификация прохода и арифметика опоздания (границы, округление вверх) |
| `tests/integration/test_api_flow.py` | 39 | студенты, эталоны, правило 1–5, события, журнал, закрытие пары, констрейнты `ABSENT`/ключа кадра/ключа пары |
| `tests/integration/test_admin_reference_api.py` | 20 | CRUD преподавателей, дисциплин, пар; отказы удаления; выдача контента и замена эталона |
| `tests/integration/test_manual_attendance_edit.py` | 22 | ручное редактирование: пересчёт задержки, `PRESENT` без задержки, снятие кадра, защита от перезаписи |
| `tests/integration/test_unknown_detections.py` | 15 | нераспознанные кадры: приём, идемпотентность повтора, что журнал посещаемости не затронут, фильтры, счётчики причин, CHECK-и в БД |
| `tests/integration/test_attendance_report.py` | 13 | отчёт за период: матрица, границы включительно, сохранение переведённого студента, обязательность и лимит параметров, признаки ручной правки в ячейке |
| **Итого** | **125** | |

Отдельно `scripts/smoke.ps1` — 29 проверок схемы и констрейнтов прямым SQL (см. «Основные команды»); он перезапускаем и потому идемпотентен.

Тесты не отключают фоновое закрытие пар (оно в lifespan приложения, а тесты ходят HTTP). Вместо этого каждый тест берёт свою пару: своя группа и дата «завтра» — истечь такая пара не может ни при каком времени суток.

# Стек
Frontend: Vite + React (+ Tailwind CSS, MUI или другие для быстрого создания таблиц).
Backend: Python 3.10+ + FastAPI.
Computer Vision / AI: OpenCV (захват RTSP-потока) + PyTorch/InsightFace для распознавания лиц (распознавание с GPU CUDA).
Database и ORM: PostgreSQL + SQLAlchemy + Alembic.
Storage (картинки): SeaweedFS (S3-совместимое хранилище, смонтировано в Docker).
Background Tasks: Redis + Celery.
Интеграции: requests / httpx.
Деплой: Docker + Docker Compose.

## Стек с описанием:
- Frontend (Vite + React + Tailwind CSS/MUI): Обеспечит быструю разработку и высокую производительность пользовательского интерфейса для удобной работы преподавателей с динамическими таблицами, дашбордами и отчетами посещаемости.
- Backend (Python 3.10+ + FastAPI): Выбран за встроенную асинхронность и высокую скорость работы, что критически необходимо для стабильной обработки параллельных запросов от интерфейса, камер и фоновых задач.
- Computer Vision / AI (OpenCV + PyTorch/InsightFace): Является ядром системы для захвата видеопотока в реальном времени (OpenCV) и обеспечения требуемой точности распознавания лиц не ниже 95% за счет аппаратного ускорения на видеокартах (InsightFace + CUDA (NVIDIA)).
- Database и ORM (PostgreSQL + SQLAlchemy + Alembic): Надежная реляционная база данных в связке с современными инструментами управления структурой (ORM/миграции) гарантирует безопасное хранение расписания, отчетов и связей с биометрическими профилями студентов.
- Storage (SeaweedFS): Локальное S3-совместимое хранилище позволяет безопасно и эффективно хранить эталонные фотографии (биометрию) и доказательные кадры изолированно от базы данных, предотвращая ее раздувание и падение производительности. Приложение говорит с ним по generic S3 API (aioboto3), поэтому замена продукта за эндпоинтом кода приложения не касается. MinIO был заменён: официальные образы недоступны для загрузки из нашей среды.
- Background Tasks (Redis + Celery): Связка необходима для обработки ресурсоемких задач в фоновом режиме, что исключает зависание интерфейса и гарантирует передачу отметок в электронный журнал КГУ без потерь даже при временных сбоях сети.
- Интеграции (requests / httpx): Эти HTTP-клиенты обеспечат надежную маршрутизацию и отправку данных из нашей системы напрямую во внешнее API существующего электронного журнала университета.
- Деплой (Docker + Docker Compose): Контейнеризация гарантирует быстрое, изолированное и безошибочное развертывание всей сложной архитектуры проекта (включая специфические зависимости нейросетей) на серверах КГУ.

# Схема БД

Эталон описания — `db/models.py`; миграции 0001–0005 её воспроизводят. Картинка `Инфа о проекте/ERD.png` относится к схеме до 0003 и сейчас устарела.

Временные колонки — `timestamptz` (с зоной), а `lesson_date`/`start_time`/`end_time` хранятся отдельно: сдвиг часовой пояса не должен переносить учебный день.

**1. teachers** — ограничение доступа: вход только у авторизованного преподавателя.
- `id` (PK)
- `full_name` (varchar 255)
- `login` (varchar 100, UNIQUE)
- `password_hash` (varchar 255) — bcrypt, в ответы не отдаётся

**2. students** — управление базовыми данными.
- `id` (PK)
- `full_name` (varchar 255, NOT NULL)
- `group_number` (varchar 20, NOT NULL) — CHECK формата `^\d{2}-[А-ЯЁ]{2,3}[а-яё]{2}-\d$`, то есть `99-ААаа-9` (`23-ИСбо-1`, `23-СПОбо-1`). Решение заказчика от 19.11.2026, отменяющее вариант 08.11.2026 (`99-АААаа-99`): номер курса теперь ОДНОЙ цифрой, строчных букв ровно две. Прежние номера (`01-ФИИтт-01`, `02-ТИПП-02`) новому формату НЕ удовлетворяют — миграция 0006 на них падает с внятным текстом, стенд пересоздаётся сидами
- `is_active` (boolean, default true) — мягкое удаление, чтобы отчисление не ломало старые журналы

**3. student_photos** (биометрия) — от 1 до 5 фото на устойчивость к очкам/причёскам.
- `id` (PK)
- `student_id` (FK, ON DELETE CASCADE)
- `photo_url` (varchar 512, NOT NULL, UNIQUE) — ключ объекта `biometrics/<uuid4>.jpg`, формат закреплен CHECK
- `content_hash` (char 64, nullable) — SHA-256 содержимого; NULL у строк до 0002
- `created_at`

**4. disciplines** — «один журнал — одна дисциплина».
- `id` (PK)
- `name` (varchar 255, NOT NULL)
- `teacher_id` (FK, ON DELETE RESTRICT)
- `created_at`
- UNIQUE `(name, teacher_id)`: два преподавателя вправе вести предмет с одинаковым названием; дубликат у одного — отказ.

**5. lessons** — база для расчёта опозданий.
- `id` (PK)
- `discipline_id` (FK, ON DELETE CASCADE)
- `group_number` (varchar 20, NOT NULL) — группа, для которой пара. Из неё считается состав журнала: «должны быть» — это активные студенты группы, а не набор пришедших. Формат — тот же regex, что у students.
- `lesson_date` (date), `start_time` (time), `end_time` (time) — CHECK `end_time > start_time`
- `room_number` (varchar 50, nullable) — аудитория, на посещаемость не влияет
- `closed_at` (timestamptz, nullable) — NULL означает «пара не закрыта». По наличию строк ABSENT это определить нельзя: на пару могли прийти все.
- UNIQUE `(discipline_id, group_number, lesson_date, start_time)`

**6. attendance_records** (журнал) — точное время захода, автоматический статус, ручное редактирование.
- `id` (PK)
- `student_id` (FK, ON DELETE CASCADE), `lesson_id` (FK, ON DELETE CASCADE)
- UNIQUE `(student_id, lesson_id)` — повторная доставка события не создаёт дубль
- `entry_time` (timestamptz, **nullable**) — NULL ровно у ABSENT: времени входа не было, выдумывать его нельзя
- `status` (enum: PRESENT, LATE, ABSENT)
- `delay_minutes` (integer, nullable)
- `frame_object_key` (varchar 512, nullable) — адрес доказательного кадра `frames/<lesson_id>/<uuid4>.jpg`, CHECK формата
- `is_manually_edited` (boolean, default false), `edited_at` (timestamptz, nullable)
- CHECK-и: `(status='LATE') = (delay_minutes IS NOT NULL)`, `delay_minutes >= 0`, `(status='ABSENT') = (entry_time IS NULL)`, формат ключа кадра, и «кадр только на строке с засчитанным входом» (`entry_time IS NOT NULL OR frame_object_key IS NULL`)

**7. unknown_detections** — кадры с лицом, которое не удалось опознан.

Отдельная таблица, а не строка журнала: `attendance_records.student_id` — NOT NULL, и придумывать человека для «не узнали» нельзя. Без неё метрика точности неверифицируема — знаменатель (сколько лиц было в кадре) не сохраняется.

- `id` (PK)
- `lesson_id` (FK, ON DELETE CASCADE) — пропуск привязан к занятию
- `captured_at` (timestamptz, NOT NULL) — момент детекции
- `frame_object_key` (varchar 512, NOT NULL) — доказательство; формат тот же CHECK, что у журнала
- `reason` (varchar 24, NOT NULL) — `no_match` / `below_threshold` / `multiple_faces` / `low_quality`, список закрыт CHECK; хранится varchar, а не нативный enum: причины будут добавляться, а `ALTER TYPE` дороже одного констрейнта
- `confidence` (numeric(4,3), nullable) — близость лучшего кандидата; CHECK нормирует её в 0..1, иначе это не косинус и порог по нему не подбирается
- UNIQUE `(lesson_id, frame_object_key)` — ретрай CV-процесса после обрыва сети не удваивает знаменатель метрики

Связь `students.group_number` ↔ `lessons.group_number` — **не внешний ключ**, это совпадение значений. Удаление пары или дисциплины каскадом уносит журнал, поэтому API на такое удаление отвечает отказом.

# Хранилище

S3-совместимое (SeaweedFS), два бакета. Приложение создаёт их само при старте и включает версионирование (`app.services.storage.ensure_buckets`) — отдельного шага провижининга нет.

| Бакет | Кто пишет | Формат ключа |
| --- | --- | --- |
| `biometrics` | backend (API) | `biometrics/<uuid4>.jpg` |
| `frames` | нативный CV-процесс | `frames/<lesson_id>/<uuid4>.jpg` |

- Текст формата ключа объявлен один раз — в `db/models.py` (`PHOTO_KEY_REGEX`, `FRAME_KEY_REGEX`); валидатор в `storage.py` компилируется из него же, CHECK в БД подставляет тот же текст.
- Две пары учётных данных: `STORAGE_ADMIN_*` для backend (создаёт бакеты, читает и удаляет объекты) и `CV_*` для CV-процесса. Права второй заданы декларативно в `docker/seaweedfs/entrypoint.sh` (идентичность `cv-writer`): только `Write/Read/List` на `frames`. Проверено запросом — `biometrics` для неё закрыт (`AccessDenied`), поэтому **CV получает эталоны через API backend'а** (`GET /students/{id}/photos` + `GET /photos/{id}/content`), а не из бакета — решение от 19.11.2026. Следствие: при закрытии RBAC (требование №11) CV-процессу нужна **сервисная** роль с правом чтения эталонов, иначе вход появится раньше, чем процесс сможет собрать галерею.
- Ключ кадра приходит в событии распознавания, проверяется на формат и на существование объекта, сохраняется в запись журнала и отдаётся в журнале — это доказательство отметки для разбора спорных случаев.
- `presigned`-загрузка (`storage.presigned_put_url`) в коде есть, но в API не подключена: требует `S3_ENDPOINT_PUBLIC` и доступности хранилища браузеру.
- Следствие закрытых эталонов: CV-процесс строит галерею **через API** (`GET /students/{id}/photos` + `GET /photos/{id}/content`, решение от 19.11.2026), а не из бакета. При закрытии RBAC (требование №11) ему понадобится **сервисная** роль с правом чтения эталонов — иначе вход появится раньше, чем процесс сможет собрать галерею.

# Шаблонное рассписание времени пар
* 1 пара 8:30-10:00
* 2 пара 10:10-11:40
* 3 пара 11:50-13:20
* 4 пара 14:00-15:30
* 5 пара 15:40-17:10
* 6 пара 17:20-18:50
* 7 пара 19:00-20:30

# Правила посещаемости

## Автоматическая отметка (событие распознавания)
Границы считаются от даты и времени пары (`lessons.lesson_date` + `start_time`/`end_time`), а не от дня события. Договорённость 10.11.2026.

| Время прохода | Результат |
| --- | --- |
| раньше начала пары | `PRESENT`, `delay_minutes = NULL` |
| ровно в начало пары | `LATE`, `delay_minutes = 0` |
| позже начала, но раньше конца | `LATE`, `delay_minutes` = минуты от начала, округление вверх |
| не раньше конца пары | событие НЕ записывается (исход `ignored_after_lesson_end`); отметку поставит закрытие пары |

- **Побеждает самое РАННЕЕ время входа**: при повторной доставке более позднее событие не перебивает записанное (`UNIQUE student_id + lesson_id`).
- **Запись с `is_manually_edited = TRUE` автоматическим событием не меняется** — правка преподавателя важнее кадра.
- Приходящее время без зоны трактуется как UTC (`_as_aware`); Postgres и контейнеры живут в UTC, поэтому сравнение с `now()` честно.

## ABSENT — отдельная запись
Отсутствие студента выражено строкой `status='ABSENT'` с `entry_time IS NULL`, а не отсутствием строки. Создаёт её **закрытие пары**: всем активным студентам `lesson.group_number`, у которых ещё нет отметки.

Закрывает пару одна и та же функция двумя путями:
- **планировщик** в backend (`app/services/lesson_closer.py`) — раз в `LESSON_CLOSE_INTERVAL_SECONDS` (60) секунд, плюс прогон сразу при старте; выключается `LESSON_CLOSE_ENABLED=false`;
- **кнопка** `POST /api/v1/attendance/lessons/{id}/close` — чтобы закрыть раньше срока (пару отменили, ушли из аудитории).

Операция идемпотентна и только добавляет записи, но не меняет существующие: поэтому досрочное нажатие безопасно — студент, помеченный `ABSENT`, а затем замеченный камерой, перезапишет свою строку на `PRESENT`/`LATE`.

## Ручное редактирование (требование №7)
`POST /api/v1/attendance/records` (по паре и студенту) и `PATCH /api/v1/attendance/records/{id}` (по существующей). Нужны для спорных ситуаций: камера не узнала, человек был, отметка потерялась.

- Отметка и правка принимают **только статус и время**. `delay_minutes` сервер считает сам той же формулой, что и автоматика, — иначе журнал показал бы «пришёл в 9:15» и «опоздал на 5 минут» одновременно.
- Время **после конца пары разрешено**: правило «не позже конца» ограничивает автоматику, а ручная правка существует именно для исключений из него.
- Время **в другой календарный день отвергается** (422) — CHECK на окно пары в БД нет, это единственная защита от опечатки в дате.
- `PRESENT` остаётся без задержки даже при времени позже начала: преподаватель сознательно не считает это опозданием.
- `ABSENT` обнуляет время входа и **снимает адрес кадра**: прежний кадр был доказательством входа, который только что отвергли.
- После правки `is_manually_edited = TRUE` остаётся навсегда — автоматика строку больше не тронет.

## Известные ограничения
- Реального входа нет: `Authorization` проверяется на непустоту, «кто правил» не записывается (требование №11).
- «Подошёл после конца пары» и «не подходил вовсе» в журнале неразличимы: оба дают `ABSENT` без адреса кадра. Сознательное следствие правила «поздний вход не пишем».
- Отчётность: период по группе и дисциплине отдаёт `GET /attendance/report` (матрица одним запросом). Выгрузок (CSV/XLSX), агрегатов «посещаемость в %» и срезов по преподавателю пока нет — это остаётся следующим срезом (требование №17).
