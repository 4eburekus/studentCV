"""Авторизация и регистрация преподавателей.

Модальные exec() не вызываются нигде: подменить Shiboken-метод нельзя, а
реальный показ вешает процесс. Проверяются внутренние методы (_login,
_register, _on_accept) и ask() — он свой, Python-овый, и потому патчится.
"""

import pytest
from PySide6.QtWidgets import QDialog

from attendance_app import auth
from attendance_app.ui.login_tab import (
    AddTeacherDialog,
    ChangePasswordDialog,
    CredentialsForm,
    LoginDialog,
)


@pytest.fixture
def hashed():
    return auth.hash_password("testpass")


@pytest.fixture
def two_teachers(db, hashed):
    first = db.add_teacher("ivanov", "Иванов И. И.", hashed)
    second = db.add_teacher("petrova", "Петрова А. А.", hashed)

    return {"ivanov": first, "petrova": second}


@pytest.fixture
def login_dialog(qapp, db):
    """Непоказанный диалог входа: проверяем логику, не входя в модальный цикл."""

    dialog = LoginDialog(db)

    try:
        yield dialog
    finally:
        dialog.done(QDialog.DialogCode.Rejected)
        qapp.processEvents()


# --------------------------------------------------------------------------- #
# Хеширование пароля
# --------------------------------------------------------------------------- #


def test_password_is_not_stored_plain(db, two_teachers):
    """Главное обещание функции: в файле базы пароля нет.

    Пользователь разрешил «простой вид», но база — один файл, который копируют и
    прикладывают к отчётам вместе с ФИО студентов.
    """

    row = db.get_teacher(two_teachers["ivanov"])

    assert "testpass" not in row["password"]
    assert row["password"].startswith("pbkdf2_sha256$")


def test_verify_accepts_correct_and_rejects_wrong(hashed):
    assert auth.verify_password("testpass", hashed)
    assert not auth.verify_password("testpas", hashed)
    assert not auth.verify_password("", hashed)


def test_same_password_gives_different_hashes():
    assert auth.hash_password("testpass") != auth.hash_password("testpass")


@pytest.mark.parametrize("stored", ["", None, "мусор", "a$b", "md5$1$2$3"])
def test_verify_survives_broken_hash(stored):
    assert auth.verify_password("testpass", stored) is False


def test_password_problem():
    assert auth.password_problem("") == "Введите пароль."
    assert auth.password_problem("123")
    assert auth.password_problem("abcd", "abce")
    assert auth.password_problem("abcd", "abcd") is None


def test_login_problem():
    assert auth.login_problem("")
    assert auth.login_problem("   ")
    assert auth.login_problem("иванов иван")
    assert auth.login_problem("  ivanov  ") is None, "пробелы по краям нормализуем сами"


def test_normalize_login():
    assert auth.normalize_login("  Ivanov  ") == "ivanov"
    assert auth.normalize_login("ИВАНОВ") == "иванов"
    assert auth.normalize_login(None) == ""


# --------------------------------------------------------------------------- #
# Хранение учёток
# --------------------------------------------------------------------------- #


def test_add_and_find_teacher(db, hashed):
    teacher_id = db.add_teacher("ivanov", "Иванов И. И.", hashed)

    assert teacher_id is not None
    assert db.teacher_by_login("ivanov")["full_name"] == "Иванов И. И."


def test_login_is_case_insensitive_on_entry(db, hashed):
    """Человек печатает логин как привык — вход не должен зависеть от регистра."""

    db.add_teacher("ivanov", "Иванов И. И.", hashed)

    assert db.teacher_by_login("IVANOV") is not None
    assert db.teacher_by_login("  ivanov ") is not None


def test_duplicate_login_rejected(db, hashed):
    db.add_teacher("ivanov", "Первый", hashed)

    assert db.add_teacher("ivanov", "Второй", hashed) is None
    assert db.teacher_count() == 1


def test_same_login_different_case_is_duplicate(db, hashed):
    """Иначе «Ivanov» и «ivanov» дали бы две учётки одному человеку."""

    db.add_teacher("ivanov", "Первый", hashed)

    assert db.add_teacher("IVANOV", "Второй", hashed) is None


def test_empty_login_or_password_rejected(db, hashed):
    with pytest.raises(ValueError):
        db.add_teacher("   ", "Кто-то", hashed)

    with pytest.raises(ValueError):
        db.add_teacher("ok", "Кто-то", "")


def test_full_name_falls_back_to_login(db, hashed):
    teacher_id = db.add_teacher("ivanov", "   ", hashed)

    assert db.get_teacher(teacher_id)["full_name"] == "ivanov"


def test_touch_login_records_time(db, two_teachers):
    assert db.get_teacher(two_teachers["ivanov"])["last_login"] is None

    db.touch_login(two_teachers["ivanov"])

    assert db.get_teacher(two_teachers["ivanov"])["last_login"]


def test_set_password_replaces_old(db, two_teachers, hashed):
    db.set_password(two_teachers["ivanov"], auth.hash_password("another"))
    row = db.get_teacher(two_teachers["ivanov"])

    assert auth.verify_password("another", row["password"])
    assert not auth.verify_password("testpass", row["password"])


def test_delete_teacher_keeps_others(db, two_teachers):
    assert db.delete_teacher(two_teachers["ivanov"]) is True
    assert db.teacher_count() == 1
    assert db.get_teacher(two_teachers["petrova"]) is not None


def test_last_teacher_cannot_be_deleted(db, two_teachers):
    """Иначе человек закрывает себе доступ, а данные остаются в файле."""

    db.delete_teacher(two_teachers["petrova"])
    assert db.teacher_count() == 1

    assert db.delete_teacher(two_teachers["ivanov"]) is False
    assert db.teacher_count() == 1


def test_teachers_list_has_no_hashes(db, two_teachers):
    rows = db.teachers()

    assert len(rows) == 2
    assert "password" not in rows[0].keys()


# --------------------------------------------------------------------------- #
# Окно входа: первая база
# --------------------------------------------------------------------------- #


def test_first_run_opens_registration(login_dialog, db):
    assert db.teacher_count() == 0
    assert login_dialog.tabs.currentIndex() == 1, "первый запуск должен вести к регистрации"
    assert "ещё нет" in login_dialog.subtitle.text()


def test_existing_accounts_open_login(qapp, db, two_teachers):
    dialog = LoginDialog(db)

    try:
        assert dialog.tabs.currentIndex() == 0
        assert "ivanov" in dialog.subtitle.text()
    finally:
        dialog.done(QDialog.DialogCode.Rejected)


def test_submit_label_follows_tab(login_dialog):
    assert login_dialog.submit.text() == "Создать и войти"

    login_dialog.tabs.setCurrentIndex(0)
    assert login_dialog.submit.text() == "Войти"


# --------------------------------------------------------------------------- #
# Вход
# --------------------------------------------------------------------------- #


def test_login_success_records_time(login_dialog, db, two_teachers):
    login_dialog.tabs.setCurrentIndex(0)
    login_dialog.login_form.login.setText("ivanov")
    login_dialog.login_form.password.setText("testpass")

    login_dialog._login()

    assert login_dialog.teacher is not None
    assert login_dialog.teacher_id == two_teachers["ivanov"]
    assert db.get_teacher(two_teachers["ivanov"])["last_login"]


def test_login_wrong_password(login_dialog, two_teachers):
    login_dialog.tabs.setCurrentIndex(0)
    login_dialog.login_form.login.setText("ivanov")
    login_dialog.login_form.password.setText("не тот")

    login_dialog._login()

    assert login_dialog.teacher is None
    assert login_dialog.login_form.hint.text() == "Неверный логин или пароль."


def test_login_unknown_user_same_message(login_dialog, two_teachers):
    """По ответу нельзя узнать, какой логин существует в базе."""

    login_dialog.tabs.setCurrentIndex(0)
    login_dialog.login_form.login.setText("nobody")
    login_dialog.login_form.password.setText("testpass")
    login_dialog._login()

    unknown = login_dialog.login_form.hint.text()
    assert unknown == "Неверный логин или пароль."


def test_login_clears_password_on_failure(login_dialog, two_teachers):
    login_dialog.tabs.setCurrentIndex(0)
    login_dialog.login_form.login.setText("ivanov")
    login_dialog.login_form.password.setText("не тот")
    login_dialog._login()

    assert login_dialog.login_form.password.text() == ""
    assert login_dialog.login_form.login.text() == "ivanov", "логин трогать незачем"


def test_login_rejects_blank(login_dialog, two_teachers):
    login_dialog.tabs.setCurrentIndex(0)
    login_dialog.login_form.login.setText("")
    login_dialog.login_form.password.setText("testpass")
    login_dialog._login()

    assert login_dialog.teacher is None
    assert "Введите логин" in login_dialog.login_form.hint.text()


def test_login_accepts_other_case(login_dialog, two_teachers):
    login_dialog.tabs.setCurrentIndex(0)
    login_dialog.login_form.login.setText("IVANOV")
    login_dialog.login_form.password.setText("testpass")

    login_dialog._login()

    assert login_dialog.teacher_id == two_teachers["ivanov"]


# --------------------------------------------------------------------------- #
# Регистрация
# --------------------------------------------------------------------------- #


def test_register_creates_account_and_enters(login_dialog, db):
    form = login_dialog.register_form
    form.login.setText("sidorov")
    form.full_name.setText("Сидоров С. С.")
    form.password.setText("pass1234")
    form.confirmation.setText("pass1234")

    login_dialog._register()

    assert login_dialog.teacher is not None
    row = db.teacher_by_login("sidorov")
    assert row["full_name"] == "Сидоров С. С."
    assert auth.verify_password("pass1234", row["password"])


def test_register_mismatched_confirmation(login_dialog, db):
    form = login_dialog.register_form
    form.login.setText("sidorov")
    form.password.setText("pass1234")
    form.confirmation.setText("pass9999")

    login_dialog._register()

    assert login_dialog.teacher is None
    assert "не совпадают" in form.hint.text()
    assert db.teacher_count() == 0


def test_register_short_password(login_dialog, db):
    form = login_dialog.register_form
    form.login.setText("sidorov")
    form.password.setText("12")
    form.confirmation.setText("12")

    login_dialog._register()

    assert db.teacher_count() == 0
    assert "короче" in form.hint.text()


def test_register_taken_login(login_dialog, db, two_teachers):
    form = login_dialog.register_form
    form.login.setText("ivanov")
    form.password.setText("pass1234")
    form.confirmation.setText("pass1234")

    login_dialog._register()

    assert login_dialog.teacher is None
    assert "уже занят" in form.hint.text()
    assert db.teacher_count() == 2


def test_register_normalizes_login(login_dialog, db):
    form = login_dialog.register_form
    form.login.setText("  Sidorov ")
    form.password.setText("pass1234")
    form.confirmation.setText("pass1234")

    login_dialog._register()

    assert db.teacher_by_login("sidorov") is not None


# --------------------------------------------------------------------------- #
# Удобство формы
# --------------------------------------------------------------------------- #


def test_password_visibility_toggle(qapp):
    from PySide6.QtWidgets import QLineEdit

    hidden = QLineEdit.EchoMode.Password
    shown = QLineEdit.EchoMode.Normal

    form = CredentialsForm(with_confirmation=True)

    assert form.password.echoMode() == hidden
    assert form.confirmation.echoMode() == hidden

    form.toggle.click()

    assert form.password.echoMode() == shown
    assert form.confirmation.echoMode() == shown
    assert form.toggle.text() == "Скрыть пароль"

    form.toggle.click()

    assert form.password.echoMode() == hidden
    assert form.toggle.text() == "Показать пароль"


def test_enter_submits(login_dialog, two_teachers):
    """Enter в поле пароля входит — иначе каждый раз тянуться к мышке."""

    login_dialog.tabs.setCurrentIndex(0)
    login_dialog.login_form.login.setText("ivanov")
    login_dialog.login_form.password.setText("testpass")
    login_dialog.login_form.password.returnPressed.emit()

    assert login_dialog.teacher is not None


def test_hint_clears_on_tab_switch(login_dialog, two_teachers):
    login_dialog.tabs.setCurrentIndex(0)
    login_dialog.login_form.hint.setText("ошибка")

    login_dialog.tabs.setCurrentIndex(1)

    assert login_dialog.login_form.hint.text() == ""


# --------------------------------------------------------------------------- #
# Точка входа приложения
# --------------------------------------------------------------------------- #


def test_login_returns_none_when_cancelled(db, monkeypatch):
    from attendance_app import main_window

    monkeypatch.setattr(LoginDialog, "ask", lambda self: False, raising=True)

    assert main_window.login(db) is None


def test_login_returns_teacher(db, two_teachers, monkeypatch):
    from attendance_app import main_window

    def enter(self):
        self.teacher = self.db.get_teacher(self.db.teacher_by_login("ivanov")["id"])
        return True

    monkeypatch.setattr(LoginDialog, "ask", enter, raising=True)

    assert main_window.login(db)["login"] == "ivanov"


def test_login_closes_its_own_connection(db, monkeypatch):
    """Без переданной базы окно входа открывает своё соединение и закрывает его.

    Иначе после каждой попытки входа в процессе остаётся открытая SQLite — на
    Windows это мешает удалить/переместить файл базы.
    """

    from attendance_app import main_window
    from attendance_app.db import Database

    opened = []

    class TrackedDatabase(Database):
        def __init__(self, path=None, shared=None):
            super().__init__(path, shared)
            opened.append(self)

    monkeypatch.setattr(main_window, "Database", TrackedDatabase, raising=True)
    monkeypatch.setattr(LoginDialog, "ask", lambda self: False, raising=True)

    assert main_window.login() is None
    assert len(opened) == 1
    assert opened[0] is not db, "должно быть своё соединение, а не чужое"


# --------------------------------------------------------------------------- #
# Смена пароля и добавление преподавателя
# --------------------------------------------------------------------------- #


@pytest.fixture
def change_dialog(qapp, db, teacher):
    dialog = ChangePasswordDialog(db, teacher)

    yield dialog

    dialog.done(QDialog.DialogCode.Rejected)


def test_change_password_requires_current(change_dialog, db, teacher):
    change_dialog.current.setText("не тот")
    change_dialog.new.setText("brandnew")
    change_dialog.confirm.setText("brandnew")
    change_dialog._on_accept()

    assert "Текущий пароль" in change_dialog.hint.text()
    assert auth.verify_password("testpass", db.get_teacher(teacher["id"])["password"])


def test_change_password_validates_new(change_dialog, db, teacher):
    change_dialog.current.setText("testpass")
    change_dialog.new.setText("1")
    change_dialog.confirm.setText("1")
    change_dialog._on_accept()

    assert "короче" in change_dialog.hint.text()


def test_change_password_success(change_dialog, db, teacher):
    change_dialog.current.setText("не тот")
    change_dialog.new.setText("brandnew")
    change_dialog.confirm.setText("brandnew")
    change_dialog._on_accept()

    assert "Текущий пароль" in change_dialog.hint.text()

    change_dialog.current.setText("testpass")
    change_dialog._on_accept()

    assert auth.verify_password("brandnew", db.get_teacher(teacher["id"])["password"])
    assert not auth.verify_password("testpass", db.get_teacher(teacher["id"])["password"])
    # Иначе после успешной смены на диалоге висела бы красная строка об ошибке.
    assert change_dialog.hint.text() == ""


def test_add_teacher_dialog(qapp, db):
    dialog = AddTeacherDialog(db)

    try:
        dialog.form.login.setText("sidorov")
        dialog.form.full_name.setText("Сидоров С. С.")
        dialog.form.password.setText("pass1234")
        dialog.form.confirmation.setText("pass1234")
        dialog._on_accept()

        assert dialog.created_id is not None
        row = db.teacher_by_login("sidorov")
        assert auth.verify_password("pass1234", row["password"])
    finally:
        dialog.done(QDialog.DialogCode.Rejected)


def test_add_teacher_rejects_duplicate(qapp, db, two_teachers):
    dialog = AddTeacherDialog(db)

    try:
        dialog.form.login.setText("ivanov")
        dialog.form.password.setText("pass1234")
        dialog.form.confirmation.setText("pass1234")
        dialog._on_accept()

        assert dialog.created_id is None
        assert "уже занят" in dialog.form.hint.text()
    finally:
        dialog.done(QDialog.DialogCode.Rejected)


# --------------------------------------------------------------------------- #
# Привязка окна к вошедшему
# --------------------------------------------------------------------------- #


def test_window_title_shows_teacher(logged_window, teacher):
    assert teacher["full_name"] in logged_window.windowTitle()


def test_window_without_teacher_has_plain_title(window):
    from attendance_app import config

    assert window.windowTitle() == config.APP_NAME


def test_account_menu_items(logged_window):
    account = [a for a in logged_window.menuBar().actions() if a.text() == "Аккаунт"]
    assert account, "нет меню Аккаунт"

    texts = [action.text() for action in account[0].menu().actions() if action.text()]

    assert "Сменить пароль…" in texts
    assert "Добавить преподавателя…" in texts
    assert "Сменить пользователя" in texts


def test_logout_requests_relogin(logged_window, qapp):
    logged_window._logout()
    qapp.processEvents()

    assert logged_window._relogin is True


def test_logout_without_login_still_closes(window, qapp):
    window._logout()
    qapp.processEvents()

    assert window._relogin is True


def test_change_password_without_account_informs(window, dialogs, qapp):
    """Окно без учётки (тесты, скрипты) не должно падать на смене пароля."""

    dialogs.clear()
    window._change_password()
    qapp.processEvents()

    assert dialogs.texts("information")


def test_show_teachers_lists_logins(logged_window, two_teachers, dialogs, qapp):
    dialogs.clear()
    logged_window._show_teachers()
    qapp.processEvents()

    text = " ".join(dialogs.texts("information"))
    assert "ivanov" in text and "petrova" in text
    assert "Преподавателей: 2" in text


# --------------------------------------------------------------------------- #
# Цикл запуска: вход → работа → смена пользователя
#
# app.exec() и QDialog.exec() подменить присваиванием нельзя (Shiboken), поэтому
# в приложении есть тонкие обёртки exec_app() и LoginDialog.ask().
# --------------------------------------------------------------------------- #


def test_run_returns_to_login_on_user_switch(qapp, db, teacher, wizard, monkeypatch):
    """«Сменить пользователя» открывает окно входа заново, а не завершает работу."""

    from attendance_app import main_window
    from attendance_app.main_window import MainWindow

    opened = []
    asked = []

    class SpyWindow(MainWindow):
        def __init__(self, teacher=None):
            super().__init__(teacher)
            opened.append(self)

    def fake_ask(self):
        asked.append(1)

        if len(asked) == 1:
            self.teacher = self.db.teacher_by_login("ivanov")
            return True

        return False

    def fake_exec(_app):
        opened[-1]._logout()
        return 0

    monkeypatch.setattr(LoginDialog, "ask", fake_ask, raising=True)
    monkeypatch.setattr(main_window, "MainWindow", SpyWindow, raising=True)
    monkeypatch.setattr(main_window, "exec_app", fake_exec, raising=True)

    assert main_window.run(app=qapp) == 0
    assert len(asked) == 2, "после смены пользователя вход не предложили"
    assert len(opened) == 1, f"лишних окон: {len(opened)}"
    assert opened[0].teacher["login"] == "ivanov"


def test_run_exits_when_login_cancelled(qapp, db, wizard, monkeypatch):
    """Отказ от входа завершает работу, не показав журнал."""

    from attendance_app import main_window

    shown = []

    class SpyWindow(main_window.MainWindow):
        def __init__(self, teacher=None):
            super().__init__(teacher)
            shown.append(self)

    monkeypatch.setattr(LoginDialog, "ask", lambda self: False, raising=True)
    monkeypatch.setattr(main_window, "MainWindow", SpyWindow, raising=True)

    assert main_window.run(app=qapp) == 0
    assert shown == [], "окно показано без входа"
