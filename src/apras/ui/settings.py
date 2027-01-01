"""Settings. Changes apply and save as they are made."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from apras.config import Settings
from apras.features.shortcuts import NAMES, clean, clean_name
from apras.ui.theme import HERE, MINT, font, resolve, stylesheet
from apras.voice.engines import GEMINI_VOICES, LOCAL_VOICES

MODELS = (
    ("auto", "Automatic, whichever answers soonest"),
    ("gemini-3.5-flash-lite", "Start with Flash-Lite, the quickest"),
    ("gemini-helium", "Start with Helium, stronger"),
    ("gemini-3.8-flash", "Start with 3.8 Flash, stronger"),
    ("gemini-4-neon", "Start with Neon, paid keys only"),
    ("gemini-4-carbon", "Start with Carbon, paid keys only"),
    ("local", "Only the model on this computer"),
)
# Who a key is for, what to know about it, and where to get one.
KEYS = (
    ("google", "Google key", "Free, no card", "https://aistudio.google.com/apikey"),
    ("groq", "Groq key", "Free, no card. Steps in when Google’s models cannot",
     "https://console.groq.com/keys"),
    ("cerebras", "Cerebras key", "Fastest. Paid after a trial, and needs a card",
     "https://cloud.cerebras.ai"),
)  # fmt: skip


class SettingsDialog(QDialog):
    changed = Signal(object)  # the set of field names that changed
    key_submitted = Signal(str, str)
    key_removed = Signal(str)
    preview_requested = Signal()

    def __init__(
        self, settings: Settings, sources: dict[str, str], voices: list[str], parent: QWidget
    ):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Apras settings")
        self.setMinimumSize(680, 460)
        self.resize(720, 520)
        self._theme = resolve(settings.theme)
        self._pages = QStackedWidget()
        self._tabs = QButtonGroup(self)
        self._tabs.setExclusive(True)
        self._tabs.idClicked.connect(self._pages.setCurrentIndex)
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(164)
        self._rail = QVBoxLayout(rail)
        self._rail.setContentsMargins(12, 20, 12, 12)
        self._rail.setSpacing(2)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(rail)
        outer.addWidget(self._pages, 1)
        self._delayed = QTimer(self, singleShot=True, interval=500)
        self._late: Callable[[], None] | None = None
        self._columns: list[QVBoxLayout] = []
        self._delayed.timeout.connect(lambda: self._late() if self._late else None)

        self._models(sources)
        self._listening()
        self._voice(voices)
        self._hands()
        self._actions()
        self._shortcuts()
        self._look()
        for page in self._columns:
            page.addStretch(1)
        self._rail.addStretch(1)
        self._tabs.button(0).setChecked(True)
        self.apply_theme()

    def show_page(self, title: str) -> None:
        for button in self._tabs.buttons():
            if button.text() == title:
                button.click()

    def apply_theme(self) -> None:
        t = self._theme = resolve(self.settings.theme)
        self.setStyleSheet(
            stylesheet(t)
            + f"""
            QDialog, #sheet {{ background: {t.body}; }}
            #rail {{ background: {t.well}; }}
            #rail QPushButton {{
                background: transparent; border: 1px solid transparent; border-radius: 8px;
                padding: 8px 12px; text-align: left; color: {t.muted};
            }}
            #rail QPushButton:hover {{ color: {t.text}; }}
            #rail QPushButton:checked {{ background: {t.raised}; color: {t.text}; }}
            #rail QPushButton:focus {{ border-color: {t.muted}; }}
            QCheckBox {{ spacing: 10px; }}
            QCheckBox::indicator {{
                width: 18px; height: 18px; border-radius: 5px;
                border: 1px solid {t.muted}; background: {t.well};
            }}
            QCheckBox::indicator:checked {{
                background: {MINT}; border-color: {MINT};
                image: url("{(HERE / "icons" / "tick.svg").as_posix()}");
            }}
            QCheckBox:focus {{ color: {t.text}; }}
            QCheckBox::indicator:focus {{ border: 2px solid {t.text}; }}
            """
        )

    # Building blocks

    def _section(self, title: str, about: str) -> QFormLayout:
        """A page of its own, with an entry in the list on the left."""
        tab = QPushButton(title)
        tab.setCheckable(True)
        tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tabs.addButton(tab, self._pages.count())
        self._rail.addWidget(tab)
        content = QWidget()
        content.setObjectName("sheet")
        column = QVBoxLayout(content)
        column.setContentsMargins(28, 22, 28, 28)
        column.setSpacing(10)
        scroll = QScrollArea()
        scroll.setObjectName("conversation")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        self._pages.addWidget(scroll)
        self._columns.append(column)
        heading = QLabel(title)
        heading.setFont(font(20, QFont.Weight.DemiBold))
        text = QLabel(about)
        text.setWordWrap(True)
        text.setProperty("muted", True)
        form = QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        column.addWidget(heading)
        column.addWidget(text)
        column.addSpacing(6)
        column.addLayout(form)
        return form

    @staticmethod
    def _row(form: QFormLayout, text: str, field: QWidget | QLayout) -> None:
        """One labelled row. Labels share a width, so fields line up across sections."""
        label = QLabel(text)
        label.setMinimumSize(128, 36)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if isinstance(field, QVBoxLayout):
            label.setFixedHeight(36)
        if isinstance(field, QComboBox):
            field.setMinimumWidth(280)
        if isinstance(field, QSpinBox):
            field.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            field.setFixedWidth(72)
        if isinstance(field, QWidget):
            label.setBuddy(field)
        form.addRow(label, field)

    def _set(self, name: str, value: object) -> None:
        if getattr(self.settings, name) != value:
            setattr(self.settings, name, value)
            self.changed.emit({name})

    def _set_soon(self, name: str, value: object) -> None:
        self._late = lambda: self._set(name, value)
        self._delayed.start()

    def _check(self, form: QFormLayout, name: str, text: str) -> None:
        box = QCheckBox(text)
        box.setChecked(bool(getattr(self.settings, name)))
        box.toggled.connect(lambda on: self._set(name, on))
        form.addRow(box)

    def _choice(
        self, form: QFormLayout, name: str, label: str, options: list[tuple[Any, str]]
    ) -> None:
        box = QComboBox()
        current = getattr(self.settings, name)
        if current not in [value for value, _ in options]:
            options = [*options, (current, str(current))]
        for value, text in options:
            box.addItem(text, value)
        box.setCurrentIndex([value for value, _ in options].index(current))
        box.currentIndexChanged.connect(lambda i: self._set(name, box.itemData(i)))
        self._row(form, label, box)

    def _slide(self, form: QFormLayout, name: str, label: str, low: float, high: float) -> None:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 100)
        slider.setMinimumHeight(36)
        slider.setAccessibleName(label)
        slider.setValue(round((getattr(self.settings, name) - low) / (high - low) * 100))
        slider.valueChanged.connect(
            lambda v: self._set_soon(name, round(low + (high - low) * v / 100, 2))
        )
        self._row(form, label, slider)

    # Sections

    def _models(self, sources: dict[str, str]) -> None:
        form = self._section(
            "Models",
            "Apras asks the quickest model first and moves on when one is busy, slow or used up. "
            "Your message and, when needed, a picture of the active window go to the one that "
            "answers. With a free key, Google may use what you send to improve its products.",
        )
        self.key_fields: dict[str, QLineEdit] = {}
        self._key_notes: dict[str, QLabel] = {}
        for supplier, name, about, page in KEYS:
            self._key_row(form, supplier, name, about, page, sources.get(supplier, ""))
        self._check(form, "use_local", "Let a model on this computer help (needs Ollama)")
        self._choice(form, "model", "Model", list(MODELS))
        self._choice(
            form,
            "thinking",
            "Thinking",
            [
                ("auto", "Automatic, fits the request"),
                ("minimal", "Fastest"),
                ("low", "Quick"),
                ("medium", "Balanced"),
                ("high", "Thorough"),
            ],
        )

    def _key_row(
        self, form: QFormLayout, supplier: str, name: str, about: str, page: str, source: str
    ) -> None:
        field = QLineEdit()
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setPlaceholderText("Saved. Paste to replace" if source else "Paste a key")
        field.setAccessibleName(name)
        save, more = QPushButton("Save"), QPushButton()
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(field, 1)
        row.addWidget(save)
        row.addWidget(more)
        more.setProperty("quiet", True)
        note = QLabel(about)
        note.setWordWrap(True)
        note.setProperty("muted", True)
        self.key_fields[supplier], self._key_notes[supplier] = field, note

        def submit() -> None:
            if key := field.text().strip():
                self.show_key_note(supplier, "Checking the key…")
                self.key_submitted.emit(supplier, key)

        def remove() -> None:
            self.key_removed.emit(supplier)
            field.setPlaceholderText("Paste a key")
            self.show_key_note(supplier, "The key was removed from your keychain.")

        save.clicked.connect(submit)
        field.returnPressed.connect(submit)
        if source == "system keychain":
            more.setText("Remove")
            more.clicked.connect(remove)
        else:
            more.setText("Get one")
            more.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(page)))
        both = QVBoxLayout()
        both.setSpacing(3)
        both.addLayout(row)
        both.addWidget(note)
        both.addSpacing(4)
        self._row(form, name, both)

    def show_key_note(self, supplier: str, text: str) -> None:
        self._key_notes[supplier].setText(text)

    def _listening(self) -> None:
        form = self._section(
            "Listening",
            "The wake word and transcription run on this computer. Your voice is never sent or "
            "saved.",
        )
        self._check(form, "wake_word_enabled", "Listen for the wake word")
        phrase = QLineEdit(self.settings.wake_phrase)
        phrase.editingFinished.connect(
            lambda: self._set(
                "wake_phrase", " ".join(phrase.text().lower().split()) or "hey gemini"
            )
        )
        self._row(form, "Wake word", phrase)
        self._slide(form, "wake_sensitivity", "Sensitivity", 0.0, 1.0)
        self._choice(
            form,
            "stt_model",
            "Transcription",
            [("base", "Accurate, 111 MB"), ("tiny", "Light, 30 MB")],
        )
        self._check(form, "follow_up", "Keep listening for a moment after a spoken reply")

    def _voice(self, voices: list[str]) -> None:
        form = self._section(
            "Voice",
            "Apras’s own voice runs on this computer, has no limits and sends nothing anywhere. "
            "It is an 85 MB download. Gemini’s voices suit paid keys: a free one allows about ten "
            "sentences a day. Arthur sends the words of the reply to Higgsfield, and needs its "
            "command line tool and a paid plan.",
        )
        self._check(form, "spoken_replies", "Read replies aloud")
        self._choice(
            form,
            "voice_engine",
            "Voice",
            [
                ("local", "Apras’s own, on this computer"),
                ("natural", "Gemini"),
                ("arthur", "Arthur, by Higgsfield"),
                ("system", "The voices that came with this computer"),
            ],
        )
        lists = {}
        for engine, name, label, options in (
            ("local", "local_voice", "Which one", list(LOCAL_VOICES)),
            ("natural", "natural_voice", "Which one", list(GEMINI_VOICES)),
            ("system", "voice_name", "Which one", [("", "Automatic"), *((v, v) for v in voices)]),
        ):
            self._choice(form, name, label, options)
            lists[engine] = form.rowCount() - 1

        def fitting(names: object = None) -> None:
            """Only show the list that belongs to the chosen voice."""
            for engine, row in lists.items():
                form.setRowVisible(row, self.settings.voice_engine == engine)

        self.changed.connect(fitting)
        fitting()
        preview = QPushButton("Play a sample")
        preview.clicked.connect(self._preview)
        row = QHBoxLayout()
        row.addWidget(preview)
        row.addStretch(1)
        self._row(form, "", row)
        self.voice_note = QLabel("")
        self.voice_note.setWordWrap(True)
        self.voice_note.setProperty("muted", True)
        self.voice_note.hide()
        form.addRow(self.voice_note)

    def _preview(self) -> None:
        self.voice_note.hide()
        self.preview_requested.emit()

    def show_voice_note(self, text: str) -> None:
        self.voice_note.setText(text)
        self.voice_note.show()

    def _hands(self) -> None:
        form = self._section(
            "Hands",
            "Pinch thumb and finger to take hold of the page, move to scroll, let go to release. "
            "Video stays in a process with no network access.",
        )
        self._check(form, "gestures_enabled", "Scroll with hand gestures")
        self._slide(form, "scroll_speed", "Speed", 0.25, 3.0)
        self._check(form, "natural_scroll", "Content follows my hand")
        camera = QSpinBox()
        camera.setRange(0, 9)
        camera.setValue(self.settings.camera_index)
        camera.setAccessibleName("Camera number")
        camera.valueChanged.connect(lambda v: self._set("camera_index", v))
        self._row(form, "Camera number", camera)

    def _actions(self) -> None:
        form = self._section(
            "Actions",
            "Apras never acts in password managers or types into password fields. Sending, "
            "buying, deleting and similar steps always need your yes.",
        )
        self._check(form, "look_first", "Look right away when I ask about the screen")
        self._choice(
            form,
            "confirm",
            "Ask me before",
            [("risky", "Steps that matter"), ("every", "Every click and key")],
        )
        steps = QSpinBox()
        steps.setRange(1, 60)
        steps.setValue(self.settings.max_steps)
        steps.setAccessibleName("Steps per request")
        steps.valueChanged.connect(lambda v: self._set("max_steps", v))
        self._row(form, "Steps per request", steps)

    def _shortcuts(self) -> None:
        form = self._section(
            "Shortcuts",
            "Type / in the message box to use these. Put {} where your own words should go. For "
            "example, name one “formal” and have it ask: Rewrite this more formally: {}",
        )
        self._own: list[tuple[QLineEdit, QLineEdit]] = []
        self._own_rows = QVBoxLayout()
        self._own_rows.setSpacing(8)
        form.addRow(self._own_rows)
        for name, prompt in self.settings.shortcuts.items():
            self._own_row(name, prompt)
        more = QPushButton("Add a shortcut")
        more.clicked.connect(lambda: self._own_row("", "").setFocus())
        row = QHBoxLayout()
        row.addWidget(more)
        row.addStretch(1)
        form.addRow(row)
        self.shortcut_note = QLabel("")
        self.shortcut_note.setWordWrap(True)
        self.shortcut_note.setProperty("muted", True)
        form.addRow(self.shortcut_note)

    def _own_row(self, name: str, prompt: str) -> QLineEdit:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        title, ask = QLineEdit(name), QLineEdit(prompt)
        title.setPlaceholderText("Name")
        title.setAccessibleName("Shortcut name")
        title.setFixedWidth(118)
        ask.setPlaceholderText("What to ask")
        ask.setAccessibleName("What it asks")
        ask.setCursorPosition(0)
        remove = QPushButton("Remove")
        remove.setProperty("quiet", True)
        pair = (title, ask)
        self._own.append(pair)
        for field in pair:
            field.editingFinished.connect(self._save_shortcuts)
            row.addWidget(field, 1 if field is ask else 0)
        row.addWidget(remove)
        self._own_rows.addWidget(box)

        def drop() -> None:
            self._own.remove(pair)
            box.hide()
            box.deleteLater()
            self._save_shortcuts()

        remove.clicked.connect(drop)
        return title

    def _save_shortcuts(self) -> None:
        typed = [(title.text(), ask.text().strip()) for title, ask in self._own]
        taken = [clean_name(name) for name, _ in typed if clean_name(name) in NAMES]
        self.shortcut_note.setText(
            f"/{taken[0]} is already one of Apras’s own. Pick another name." if taken else ""
        )
        self._set("shortcuts", clean({name: ask for name, ask in typed}))

    def _look(self) -> None:
        form = self._section("Appearance", "The shortcuts work in any app.")
        self._choice(
            form,
            "theme",
            "Theme",
            [("system", "Match system"), ("dark", "Dark"), ("light", "Light")],
        )
        self._check(form, "reduce_motion", "Reduce motion")
        hotkey = QLineEdit(self.settings.hotkey)
        hotkey.editingFinished.connect(
            lambda: self._set("hotkey", hotkey.text().strip().lower() or "ctrl+alt+space")
        )
        self._row(form, "Open Apras", hotkey)
        point = QLineEdit(self.settings.point_hotkey)
        point.editingFinished.connect(
            lambda: self._set("point_hotkey", point.text().strip().lower() or "ctrl+alt+a")
        )
        self._row(form, "Circle to ask", point)
