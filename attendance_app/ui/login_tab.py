"""Окно входа и регистрации преподавателя.

Зачем это нужно: журнал и эталоны лиц лежат в одном файле SQLite, и без входа
его открывает любой, кто запустил main.py. Вход это ограничение снимает.

Регистрация открыта без «кода приглашения»: приложение ставит один преподаватель
на своей машине, и усложнять ему вход нельзя. Первый запуск так и подсказывает —
создать учётную запись.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import auth, config


class CredentialsForm(QWidget):
    """Одна форма (вход или регистрация) с полем пароля и подсказкой."""

    def __init__(self, parent=None, with_confirmation: bool = False, with_name: bool = False):
        super().__init__(parent)

        form = QFormLayout(self)

        self.login = QLineEdit()
        self.login.setPlaceholderText("например: ivanov")
        self.login.setToolTip("Регистр не важен, пробелы убирать не нужно.")
        self.login.setClearButtonEnabled(True)
        form.addRow("Логин:", self.login)

        if with_name:
            self.full_name = QLineEdit()
            self.full_name.setPlaceholderText("Иванов Иван Иванович")
            self.full_name.setToolTip("Как вас подписывать в отчётах и в шапке окна.")
            form.addRow("ФИО:", self.full_name)
        else:
            self.full_name = None

        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("•" * 8)
        form.addRow("Пароль:", self.password)

        self.confirmation = None

        if with_confirmation:
            self.confirmation = QLineEdit()
            self.confirmation.setEchoMode(QLineEdit.EchoMode.Password)
            self.confirmation.setPlaceholderText("•" * 8)
            form.addRow("Пароль ещё раз:", self.confirmation)

        # Кнопка «показать»: без неё набор пароля вслепую — самая частая причина
        # «я точно ввёл правильно».
        row = QHBoxLayout()
        self.toggle = QPushButton("Показать пароль")
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self._on_toggle)
        row.addWidget(self.toggle)
        row.addStretch()
        form.addRow(row)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #b00020;")
        self.hint.setTextFormat(Qt.TextFormat.RichText)
        form.addRow(self.hint)

    def _on_toggle(self, visible: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        self.password.setEchoMode(mode)

        if self.confirmation is not None:
            self.confirmation.setEchoMode(mode)

        self.toggle.setText("Скрыть пароль" if visible else "Показать пароль")

    def clear_password(self) -> None:
        self.password.clear()

        if self.confirmation is not None:
            self.confirmation.clear()

    def focus_login(self) -> None:
        self.login.setFocus()
        self.login.selectAll()


class LoginDialog(QDialog):
    """Вход; при отсутствии учётных записей сразу предлагает создать первую."""

    def __init__(self, db, parent=None):
        super().__init__(parent)

        self.db = db
        self.teacher = None

        self.setWindowTitle("Вход преподавателя")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)

        title = QLabel(config.APP_NAME)
        font = QFont(title.font())
        font.setPointSize(font.pointSize() + 3)
        font.setBold(True)
        title.setFont(font)
        layout.addWidget(title)

        self.subtitle = QLabel("")
        self.subtitle.setWordWrap(True)
        layout.addWidget(self.subtitle)

        self.tabs = QTabWidget()
        self.login_form = CredentialsForm()
        self.register_form = CredentialsForm(with_confirmation=True, with_name=True)
        self.tabs.addTab(self.login_form, "Вход")
        self.tabs.addTab(self.register_form, "Регистрация")
        layout.addWidget(self.tabs)

        buttons = QDialogButtonBox()
        self.submit = buttons.addButton("Войти", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Отмена", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        # Enter в любом поле отправляет форму — так быстрее, чем мышкой.
        for form in (self.login_form, self.register_form):
            for widget in (form.login, form.password, form.confirmation, form.full_name):
                if widget is not None:
                    widget.returnPressed.connect(self._on_accept)

        self.tabs.currentChanged.connect(self._on_tab)
        self._setup_first_run()

    def _setup_first_run(self) -> None:
        """Пустая база: учётку создать некем, поэтому открываем регистрацию."""

        first = self.db.teacher_count() == 0

        if first:
            self.subtitle.setText(
                "Учётных записей ещё нет. Создайте первую — с ней вы будете входить "
                "в приложение."
            )
            self.tabs.setCurrentIndex(1)
            self.register_form.focus_login()
        else:
            accounts = self.db.teachers()
            names = ", ".join(row["login"] for row in accounts[:5])
            extra = " …" if len(accounts) > 5 else ""
            self.subtitle.setText(f"Войдите под своей учётной записью. Зарегистрировано: {names}{extra}")
            self.login_form.focus_login()

        self._on_tab(self.tabs.currentIndex())

    def _on_tab(self, index: int) -> None:
        registering = index == 1
        self.submit.setText("Создать и войти" if registering else "Войти")
        self.login_form.hint.setText("")
        self.register_form.hint.setText("")

    def _fail(self, form: CredentialsForm, message: str) -> None:
        form.hint.setText(message)
        form.setFocus()

    def _on_accept(self) -> None:
        if self.tabs.currentIndex() == 1:
            self._register()
        else:
            self._login()

    def _login(self) -> None:
        form = self.login_form
        login = form.login.text()
        password = form.password.text()

        problem = auth.login_problem(login)

        if problem:
            self._fail(form, problem)
            return

        row = self.db.teacher_by_login(login)

        # Одинаковое сообщение для «нет такого логина» и «не тот пароль»: по
        # ответу нельзя узнавать, какие логины здесь существуют.
        if row is None or not auth.verify_password(password, row["password"]):
            self._fail(form, "Неверный логин или пароль.")
            form.clear_password()
            return

        self.db.touch_login(row["id"])
        self.teacher = row
        self.accept()

    def _register(self) -> None:
        form = self.register_form
        login = form.login.text()
        password = form.password.text()
        confirmation = form.confirmation.text() if form.confirmation else ""

        problem = (
            auth.login_problem(login)
            or auth.password_problem(password, confirmation)
        )

        if problem:
            self._fail(form, problem)
            return

        if self.db.teacher_by_login(login) is not None:
            self._fail(form, "Такой логин уже занят — попробуйте войти.")
            return

        teacher_id = self.db.add_teacher(
            login,
            form.full_name.text() if form.full_name else "",
            auth.hash_password(password),
        )

        if teacher_id is None:
            self._fail(form, "Не удалось создать учётную запись.")
            return

        row = self.db.get_teacher(teacher_id)
        self.db.touch_login(teacher_id)
        self.teacher = row
        self.accept()

    # ------------------------------------------------------------------ #
    # Удобные точки входа
    # ------------------------------------------------------------------ #

    def ask(self) -> bool:
        """Показывает диалог и говорит, вошёл ли человек.

        Отдельный метод, а не вызов exec() на месте: exec() пришёл из Shiboken и
        подменить его нельзя (присваивание проходит молча, а вызов всё равно
        уходит в C++), поэтому без обёртки ни один тест не смог бы проверить
        ветку «отмена входа».
        """

        return self.exec() == QDialog.DialogCode.Accepted

    @property
    def teacher_id(self) -> int | None:
        return self.teacher["id"] if self.teacher is not None else None

    @property
    def teacher_name(self) -> str:
        return self.teacher["full_name"] if self.teacher is not None else ""


class ChangePasswordDialog(QDialog):
    """Смена собственного пароля: старый спрашивается обязательно.

    Без проверки старого пароля любой, кто на минуту остался за открытым
    приложением, получил бы постоянный доступ к журналу и эталонам лиц.
    """

    def __init__(self, db, teacher, parent=None):
        super().__init__(parent)

        self.db = db
        self.teacher = teacher

        self.setWindowTitle("Смена пароля")
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)

        who = QLabel(f"Учётная запись: <b>{teacher['login']}</b> ({teacher['full_name']})")
        who.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(who)

        form = QFormLayout()

        self.current = QLineEdit()
        self.current.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Текущий пароль:", self.current)

        self.new = QLineEdit()
        self.new.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Новый пароль:", self.new)

        self.confirm = QLineEdit()
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Новый пароль ещё раз:", self.confirm)

        layout.addLayout(form)

        self.toggle = QPushButton("Показать пароли")
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self._on_toggle)
        layout.addWidget(self.toggle)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #b00020;")
        layout.addWidget(self.hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for widget in (self.current, self.new, self.confirm):
            widget.returnPressed.connect(self._on_accept)

    def _on_toggle(self, visible: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password

        for widget in (self.current, self.new, self.confirm):
            widget.setEchoMode(mode)

        self.toggle.setText("Скрыть пароли" if visible else "Показать пароли")

    def _on_accept(self) -> None:
        row = self.db.get_teacher(self.teacher["id"])

        if row is None or not auth.verify_password(self.current.text(), row["password"]):
            self.hint.setText("Текущий пароль указан неверно.")
            self.current.clear()
            return

        problem = auth.password_problem(self.new.text(), self.confirm.text())

        if problem:
            self.hint.setText(problem)
            return

        self.db.set_password(row["id"], auth.hash_password(self.new.text()))
        # Подсказку снимаем: иначе после успешной смены на диалоге осталась бы
        # красная строка «Текущий пароль указан неверно».
        self.hint.setText("")
        self.accept()


class AddTeacherDialog(QDialog):
    """Добавление преподавателя из уже открытого приложения.

    Иначе второму преподавателю пришлось бы выходить из учётной записи, чтобы
    зарегистрироваться, — а вход при этом никто не требует.
    """

    def __init__(self, db, parent=None):
        super().__init__(parent)

        self.db = db
        self.created_id = None

        self.setWindowTitle("Новый преподаватель")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)

        hint = QLabel(
            "Пароль нового преподавателя задаёшь ты — он узнает его при первом "
            "входе и сможет сменить сам через «Аккаунт → Сменить пароль»."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.form = CredentialsForm(with_confirmation=True, with_name=True)
        layout.addWidget(self.form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.form.login.returnPressed.connect(self._on_accept)

    def _on_accept(self) -> None:
        form = self.form
        login = form.login.text()
        password = form.password.text()
        confirmation = form.confirmation.text() if form.confirmation else ""

        problem = auth.login_problem(login) or auth.password_problem(password, confirmation)

        if problem:
            form.hint.setText(problem)
            return

        if self.db.teacher_by_login(login) is not None:
            form.hint.setText("Такой логин уже занят.")
            return

        teacher_id = self.db.add_teacher(
            login, form.full_name.text() if form.full_name else "", auth.hash_password(password)
        )

        if teacher_id is None:
            form.hint.setText("Не удалось создать учётную запись.")
            return

        self.created_id = teacher_id
        self.accept()
