"""Пути проекта и импортируемость cv_module.

Перенос _check_paths.py в pytest. Защищаемое правило: BASE_DIR — корень
проекта, а не папка attendance_app (иначе data/ и cv_module ищутся не там).
"""

import sys
from pathlib import Path

import pytest

from attendance_app import config
from attendance_app.config import BASE_DIR


def test_base_dir_is_project_root():
    assert BASE_DIR.name.lower() != "attendance_app", "BASE_DIR указывает в пакет приложения"
    assert (BASE_DIR / "main.py").is_file(), f"в BASE_DIR нет main.py: {BASE_DIR}"
    assert (BASE_DIR / "cv_module").is_dir(), f"в BASE_DIR нет cv_module: {BASE_DIR}"


def test_derived_paths_are_inside_data_dir():
    # autouse-фикстура isolated_paths переводит DATA_DIR в tmp_path, поэтому
    # проверяем структуру (что всё выведено из DATA_DIR), а не конкретную папку.
    assert config.DB_PATH == config.DATA_DIR / "attendance.db", config.DB_PATH
    assert config.PHOTOS_DIR == config.DATA_DIR / "photos", config.PHOTOS_DIR
    assert config.EXPORT_DIR == config.DATA_DIR / "exports", config.EXPORT_DIR


def test_cv_dir_points_to_insightface():
    assert config.CV_DIR == BASE_DIR / "cv_module" / "insightface", config.CV_DIR
    assert (config.CV_DIR / "face.py").is_file(), "рядом с CV_DIR нет face.py"
    assert (config.CV_DIR / "matcher.py").is_file(), "рядом с CV_DIR нет matcher.py"
    assert (config.CV_DIR / "overlay.py").is_file(), "рядом с CV_DIR нет overlay.py"


def test_paths_are_absolute():
    for name in ("BASE_DIR", "DATA_DIR", "DB_PATH", "PHOTOS_DIR", "EXPORT_DIR", "CV_DIR"):
        path = getattr(config, name)
        assert path.is_absolute(), f"config.{name} не абсолютный: {path}"


def test_ensure_dirs_creates_structure(tmp_path, monkeypatch):
    data = tmp_path / "fresh" / "data"

    monkeypatch.setattr(config, "DATA_DIR", data, raising=False)
    monkeypatch.setattr(config, "PHOTOS_DIR", data / "photos", raising=False)
    monkeypatch.setattr(config, "EXPORT_DIR", data / "exports", raising=False)

    assert not data.exists(), "папка должна отсутствовать до вызова ensure_dirs"

    config.ensure_dirs()

    assert data.is_dir(), "ensure_dirs не создал DATA_DIR"
    assert (data / "photos").is_dir(), "ensure_dirs не создал PHOTOS_DIR"
    assert (data / "exports").is_dir(), "ensure_dirs не создал EXPORT_DIR"


def test_ensure_dirs_is_idempotent(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data, raising=False)
    monkeypatch.setattr(config, "PHOTOS_DIR", data / "photos", raising=False)
    monkeypatch.setattr(config, "EXPORT_DIR", data / "exports", raising=False)

    config.ensure_dirs()
    config.ensure_dirs()  # повторный вызов не должен бросать

    assert data.is_dir()


def test_add_cv_to_path_makes_modules_importable():
    """cv_module импортирует себя плоскими именами — их надо видеть после add_cv_to_path."""

    config.add_cv_to_path()

    assert str(config.CV_DIR) in sys.path, "CV_DIR не добавлен в sys.path"

    for module_name in ("face", "matcher", "overlay"):
        module = __import__(module_name)
        origin = Path(module.__file__).resolve().parent
        assert origin == config.CV_DIR, (
            f"модуль {module_name} импортирован не из CV_DIR: {module.__file__}"
        )


def test_add_cv_to_path_is_idempotent():
    config.add_cv_to_path()
    config.add_cv_to_path()

    assert sys.path.count(str(config.CV_DIR)) == 1, "CV_DIR добавлен в sys.path дважды"


def test_cv_service_imports_without_gui():
    """Сервисный слой должен импортироваться без окон (используется потоком камеры)."""

    from attendance_app import cv_service

    assert hasattr(cv_service, "ReferenceLoader"), "в cv_service нет ReferenceLoader"


def test_reference_loader_resolves_photos_dir_at_call_time(tmp_path, monkeypatch):
    """Как и Database: путь берётся в момент вызова, иначе его нельзя подменить в тесте."""

    from attendance_app.cv_service import ReferenceLoader

    photos = tmp_path / "custom_photos"
    monkeypatch.setattr(config, "PHOTOS_DIR", photos, raising=False)

    loader = ReferenceLoader(db=None, processor=None)

    assert loader.photos_dir == photos, (
        f"ReferenceLoader замер на {loader.photos_dir}, а не на config.PHOTOS_DIR"
    )


def test_isolated_paths_fixture_redirects_defaults(isolated_paths, db):
    """После изоляции база создаётся в tmp_path, а не в боевом data/."""

    assert db.path == isolated_paths["db"]
    assert db.path.is_file(), "Database не создала файл по изолированному пути"
    assert BASE_DIR / "data" / "attendance.db" != db.path


def test_default_paths_module_constants_shape():
    """Структура имён путей: data/attendance.db, data/photos, data/exports."""

    assert config.DB_PATH.parent == config.DATA_DIR
    assert config.DB_PATH.name == "attendance.db"
    assert config.PHOTOS_DIR.name == "photos"
    assert config.EXPORT_DIR.name == "exports"
    assert config.CV_DIR.name == "insightface"
    assert config.CV_DIR.parent.name == "cv_module"


def test_max_references_is_five():
    assert config.MAX_REFERENCES == 5, "требование «от 1 до 5 эталонов» изменилось молча"


@pytest.mark.parametrize(
    "status", [config.STATUS_PRESENT, config.STATUS_LATE, config.STATUS_ABSENT]
)
def test_status_labels_complete(status):
    assert status in config.STATUS_LABELS, f"нет метки для статуса {status}"
    assert status in config.STATUS_NAMES, f"нет названия для статуса {status}"
