"""The conversation: questions, answers, what Apras did, and what it needs a yes for."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from apras.ui.suggest import suggestions
from apras.ui.theme import AMBER, MINT, ROSE, Theme, alpha, draw_icon, font

KEY_PAGE = "https://aistudio.google.com/apikey"


class Answer(QTextBrowser):
    """Markdown that sizes itself to its content."""

    link = Signal(str)
    looked_up = Signal(int)  # a sentence whose place in the window is wanted

    def __init__(self, theme: Theme):
        super().__init__()
        self.setOpenLinks(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet("background: transparent; border: 0;")
        self.document().setDocumentMargin(0)
        self.document().setIndentWidth(20)
        self.document().setDefaultFont(font(16))
        self.anchorClicked.connect(self._clicked)
        self._text = ""
        self._sources: list[tuple[int, str]] = []
        self._ranges: dict[int, tuple[int, int]] = {}
        self._lit = -1
        self._theme = theme
        self._pending = QTimer(self, singleShot=True, interval=30)
        self._pending.timeout.connect(self._render)

    @property
    def text(self) -> str:
        return self._text

    def append_text(self, text: str) -> None:
        self._text += text
        if not self._pending.isActive():
            self._pending.start()

    def set_text(self, text: str) -> None:
        self._text = text
        self._render()

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self._render()

    def _clicked(self, url: QUrl) -> None:
        if url.scheme() == "lens":
            self.looked_up.emit(int(url.path() or 0))
        else:
            self.link.emit(url.toString())

    def set_sources(self, sources: list[tuple[int, str]]) -> None:
        """Sentences that point at something in the window: their numbers and their words."""
        self._sources = sources
        self._render()

    def light(self, number: int) -> None:
        """Tint the sentence that is being shown. -1 for none."""
        self._lit = number
        place = self._ranges.get(number)
        if place is None:
            self.setExtraSelections([])
            return
        chosen = QTextEdit.ExtraSelection()
        cursor = QTextCursor(self.document())
        cursor.setPosition(place[0])
        cursor.setPosition(place[1], QTextCursor.MoveMode.KeepAnchor)
        chosen.cursor = cursor  # type: ignore[attr-defined]
        chosen.format.setBackground(alpha(AMBER, 0.24))  # type: ignore[attr-defined]
        self.setExtraSelections([chosen])

    def _link_sources(self) -> None:
        """Make each sentence with a source clickable, with a small ring behind it to say so."""
        self._ranges = {}
        after = 0
        for number, words in self._sources:
            pattern = r"\W+".join(re.escape(word) for word in re.findall(r"\w+", words))
            plain = self.document().toPlainText()
            found = re.search(pattern, plain[after:]) if pattern else None
            if found is None:
                continue
            start, end = after + found.start(), after + found.end()
            while end < len(plain) and plain[end] in ".!?…%)\"”’'":
                end += 1
            cursor = QTextCursor(self.document())
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            link = QTextCharFormat()
            link.setAnchor(True)
            link.setAnchorHref(f"lens:{number}")
            link.setForeground(QColor(self._theme.text))
            link.setFontUnderline(False)
            link.setToolTip("Show where this is")
            cursor.mergeCharFormat(link)
            cursor.setPosition(end)
            ring = QTextCharFormat(link)
            ring.setForeground(QColor(AMBER if self._theme.name == "dark" else "#8A5A00"))
            cursor.insertText("\u00a0\u25ce", ring)
            self._ranges[number] = (start, end)
            after = end + 2

    def _render(self) -> None:
        link = MINT if self._theme.name == "dark" else "#1D6B52"
        self.document().setDefaultStyleSheet(f"a {{ color: {link}; }}")
        self.document().setMarkdown(self._text)
        cursor = QTextCursor(self.document())
        cursor.select(QTextCursor.SelectionType.Document)
        spacing = QTextBlockFormat()
        spacing.setLineHeight(138, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor.mergeBlockFormat(spacing)
        self._style_code()
        self._link_sources()
        self._fit()
        if self._lit >= 0:
            self.light(self._lit)

    def _style_code(self) -> None:
        """Give fenced code its own ground, and inline code a font that exists everywhere."""
        block = self.document().firstBlock()
        while block.isValid():
            form = block.blockFormat()
            if form.hasProperty(QTextFormat.Property.BlockCodeFence):
                form.setBackground(QColor(self._theme.well))
                form.setLeftMargin(0)
                form.setTextIndent(10)
                QTextCursor(block).setBlockFormat(form)
            fragments = block.begin()
            while not fragments.atEnd():
                piece = fragments.fragment()
                if piece.charFormat().fontFixedPitch():
                    face = font(14)
                    face.setFamilies(["SF Mono", "Menlo", "Cascadia Mono", "DejaVu Sans Mono"])
                    mono = QTextCharFormat()
                    mono.setFont(face)
                    cursor = QTextCursor(self.document())
                    cursor.setPosition(piece.position())
                    cursor.setPosition(
                        piece.position() + piece.length(), QTextCursor.MoveMode.KeepAnchor
                    )
                    cursor.mergeCharFormat(mono)
                fragments += 1
            block = block.next()

    def _fit(self) -> None:
        self.document().setTextWidth(self.viewport().width())
        self.setFixedHeight(max(24, round(self.document().size().height()) + 2))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()


class Question(QWidget):
    def __init__(self, text: str, theme: Theme):
        super().__init__()
        self._theme = theme
        row = QHBoxLayout(self)
        row.setContentsMargins(56, 0, 0, 0)
        row.addStretch(1)
        self._label = QLabel(text)
        self._label.setWordWrap(True)
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._label.setFont(font(16, QFont.Weight.Medium))
        self._label.setContentsMargins(14, 8, 14, 9)
        natural = self._label.fontMetrics().horizontalAdvance(text) + 30
        self._label.setMinimumWidth(min(natural, 320))
        row.addWidget(self._label)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._theme.raised))
        p.drawRoundedRect(QRectF(self._label.geometry()), 15, 15)


class ActionLine(QWidget):
    """One thing Apras did or was stopped from doing."""

    ICONS = {
        "running": "mouse-pointer-2",
        "done": "check",
        "blocked": "ban",
        "declined": "ban",
        "failed": "x",
        "note": "eye",
        "typed": "keyboard",
    }

    def __init__(self, text: str, state: str, theme: Theme):
        super().__init__()
        self._theme, self.state = theme, state
        row = QHBoxLayout(self)
        row.setContentsMargins(26, 0, 0, 0)
        self._label = QLabel()
        self._label.setWordWrap(True)
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        self._label.setFont(font(14))
        self._label.setProperty("muted", True)
        row.addWidget(self._label)
        self.set(text, state)

    def set(self, text: str, state: str) -> None:
        self.state = state
        prefix = {"blocked": "Not done. ", "declined": "You said no: "}.get(state, "")
        self._label.setText(prefix + text)
        self.update()

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        color = self._theme.muted
        if self.state == "done":
            color = MINT if self._theme.name == "dark" else "#1D6B52"
        elif self.state in ("blocked", "declined", "failed"):
            color = AMBER if self._theme.name == "dark" else "#8A5A00"
        draw_icon(p, self.ICONS.get(self.state, "check"), color, QRectF(1, 2, 15, 15))


class Steps(QWidget):
    """What Apras did for one request. Folds into a single line once the work is over."""

    KEEP_OPEN = 2

    def __init__(self, theme: Theme):
        super().__init__()
        self._theme = theme
        self._began = time.monotonic()
        self.lines: list[ActionLine] = []
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(7)
        self._summary = Fold(theme)
        self._summary.toggled.connect(self._unfold)
        self._summary.hide()
        self._column.addWidget(self._summary)

    @property
    def last(self) -> ActionLine | None:
        return self.lines[-1] if self.lines else None

    def add(self, text: str, state: str) -> None:
        line = ActionLine(text, state, self._theme)
        self.lines.append(line)
        self._column.addWidget(line)

    def finish(self) -> None:
        """Fold, unless there is little to fold or something went wrong and should stay in view."""
        done = all(line.state in ("done", "note", "typed") for line in self.lines)
        if len(self.lines) <= self.KEEP_OPEN or not done or self._summary.isVisibleTo(self):
            return
        seconds = max(1, round(time.monotonic() - self._began))
        took = f"{seconds} seconds" if seconds != 1 else "1 second"
        self._summary.setText(f"{len(self.lines)} steps in {took}")
        self._summary.show()
        self._unfold(False)

    def _unfold(self, open_: bool) -> None:
        for line in self.lines:
            line.setVisible(open_)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self._summary.restyle(theme)
        for line in self.lines:
            line.restyle(theme)


class Fold(QAbstractButton):
    """A quiet line that opens to show more."""

    def __init__(self, theme: Theme):
        super().__init__()
        self._theme = theme
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(font(14))

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 30, 22)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        lit = self.underMouse() or self.hasFocus()
        ink = self._theme.text if lit else self._theme.muted
        p.save()
        p.translate(8.5, self.height() / 2)
        p.rotate(90 if self.isChecked() else 0)
        draw_icon(p, "chevron-right", ink, QRectF(-7.5, -7.5, 15, 15))
        p.restore()
        p.setPen(QColor(ink))
        p.setFont(self.font())
        p.drawText(self.rect().adjusted(24, 0, 0, -1), Qt.AlignmentFlag.AlignVCenter, self.text())


class Waiting(QWidget):
    """A seam of light that runs along a hairline until the first word arrives."""

    def __init__(self, theme: Theme, still: bool = False):
        super().__init__()
        self._theme = theme
        self._began = time.monotonic()
        self.setFixedHeight(20)
        self.setAccessibleName("Waiting for the reply")
        self._timer = QTimer(self, interval=33)
        self._timer.timeout.connect(self.update)
        if not still:
            self._timer.start()

    def restyle(self, theme: Theme) -> None:
        self._theme = theme

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        middle, reach = self.height() / 2, 132.0
        t = ((time.monotonic() - self._began) * 0.75) % 1.0 if self._timer.isActive() else 0.4
        place = -0.25 + 1.5 * t
        light = QLinearGradient(QPointF(0, 0), QPointF(reach, 0))
        for offset, strength in ((-0.24, 0.0), (0.0, 1.0), (0.10, 0.0)):
            at = place + offset
            if 0 <= at <= 1:
                light.setColorAt(at, alpha(ROSE, strength))
        p.fillRect(QRectF(0, middle, reach, 1), QColor(self._theme.line))
        p.fillRect(QRectF(0, middle - 0.5, reach, 2), light)


class Reply(QWidget):
    """An answer, and what can be done with it once it is complete."""

    speak = Signal(str)
    looked_up = Signal(object, int)

    def __init__(self, theme: Theme):
        super().__init__()
        self.answer = Answer(theme)
        self.telling: Any = None  # where the answer's sentences came from
        self.answer.looked_up.connect(lambda n: self.looked_up.emit(self.telling, n))
        self._copy = Tool("copy", "Copy", theme)
        self._say = Tool("volume-2", "Read aloud", theme)
        self._copy.clicked.connect(self._copied)
        self._say.clicked.connect(lambda: self.speak.emit(self.answer.text))
        self._row = QWidget()
        row = QHBoxLayout(self._row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for tool in (self._copy, self._say):
            row.addWidget(tool)
        self._about = QLabel()
        self._about.setProperty("muted", True)
        self._about.setFont(font(13))
        self._about.setToolTip("Which model answered, and how soon it started")
        row.addWidget(self._about)
        row.addStretch(1)
        self._row.hide()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addWidget(self.answer)
        column.addWidget(self._row)

    def set_telling(self, telling: Any) -> None:
        self.telling = telling
        beats = telling.story.beats
        self.answer.set_sources([(n, b.text) for n, b in enumerate(beats) if b.marks])

    def show_tools(self, on: bool, about: str = "") -> None:
        self._about.setText(about or self._about.text())
        self._row.setVisible(on)

    def _copied(self) -> None:
        QGuiApplication.clipboard().setText(self.answer.text)
        self._copy.confirm("Copied")

    def restyle(self, theme: Theme) -> None:
        self.answer.restyle(theme)
        self._copy.restyle(theme)
        self._say.restyle(theme)


class Problem(QWidget):
    """What went wrong, with the one button that helps."""

    pressed = Signal()

    def __init__(self, text: str, button: str, theme: Theme):
        super().__init__()
        self._line = ActionLine(text, "failed", theme)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(self._line)
        self.button = QPushButton(button)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self.pressed)
        row = QHBoxLayout()
        row.setContentsMargins(26, 0, 0, 0)
        row.addWidget(self.button)
        row.addStretch(1)
        column.addLayout(row)

    def restyle(self, theme: Theme) -> None:
        self._line.restyle(theme)


class Tool(QAbstractButton):
    """A small icon button that sits under an answer."""

    def __init__(self, icon: str, tip: str, theme: Theme):
        super().__init__()
        self._icon = self._shown = icon
        self._tip, self._theme = tip, theme
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setFixedSize(24, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def confirm(self, tip: str) -> None:
        self._shown = "check"
        self.setAccessibleName(tip)
        self.update()
        QTimer.singleShot(1400, self, self._reset)

    def _reset(self) -> None:
        self._shown = self._icon
        self.setAccessibleName(self._tip)
        self.update()

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        lit = self.underMouse() or self.hasFocus()
        ink = self._theme.text if lit else self._theme.muted
        draw_icon(p, self._shown, ink, QRectF(0, 5, 15, 15))


class Card(QFrame):
    def __init__(self, theme: Theme, outline: str = ""):
        super().__init__()
        self._outline = outline
        self._theme = theme
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(16, 14, 16, 15)
        self.column.setSpacing(10)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(self._outline or self._theme.line), 1.5 if self._outline else 1))
        p.setBrush(QColor(self._theme.well))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)


def _button(text: str, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    if kind:
        button.setProperty(kind, True)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


class ConfirmCard(Card):
    answered = Signal(str)

    def __init__(self, question: str, app: str, can_remember: bool, theme: Theme):
        super().__init__(theme, AMBER)
        title = QLabel(question if question.endswith("?") else f"{question}?")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        title.setFont(font(17, QFont.Weight.DemiBold))
        where = QLabel(f"In {app}")
        where.setProperty("muted", True)
        self.column.addWidget(title)
        self.column.addWidget(where)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.yes = _button("Allow once", "primary")
        self.yes.clicked.connect(lambda: self._answer("once"))
        row.addWidget(self.yes)
        if can_remember:
            task = _button("Allow for this task")
            task.clicked.connect(lambda: self._answer("task"))
            row.addWidget(task)
        no = _button("Don’t", "quiet")
        no.clicked.connect(lambda: self._answer("no"))
        row.addWidget(no)
        row.addStretch(1)
        self.column.addLayout(row)

    def _answer(self, value: str) -> None:
        self.answered.emit(value)


class KeyCard(Card):
    """First run: Apras cannot do anything without a key, so ask for it right here."""

    submitted = Signal(str)
    others = Signal()

    def __init__(self, theme: Theme):
        super().__init__(theme)
        title = QLabel("Connect Apras")
        title.setFont(font(21, QFont.Weight.DemiBold))
        body = QLabel(
            "Paste a Google AI Studio key. It is free, needs no card, and gives Apras several "
            "models to switch between. It is stored in your system keychain and only ever sent "
            "to Google."
        )
        body.setWordWrap(True)
        self.field = QLineEdit()
        self.field.setPlaceholderText("Google AI Studio key")
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.returnPressed.connect(self._submit)
        self.connect_button = _button("Connect", "primary")
        self.connect_button.clicked.connect(self._submit)
        get = _button("Get a free key", "quiet")
        get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(KEY_PAGE)))
        other = _button("Other ways", "quiet")
        other.setToolTip("Groq, Cerebras or a model on this computer")
        other.clicked.connect(self.others)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.connect_button)
        row.addWidget(get)
        row.addWidget(other)
        row.addStretch(1)
        self.note = QLabel(
            "With a free key, Google may use what you send to improve its products, and people "
            "may review it. A project with billing turned on is not used that way."
        )
        self.note.setWordWrap(True)
        self.note.setProperty("muted", True)
        self.note.setFont(font(14))
        for widget in (title, body, self.field):
            self.column.addWidget(widget)
        self.column.addLayout(row)
        self.column.addWidget(self.note)

    def _submit(self) -> None:
        key = self.field.text().strip()
        if key:
            self.connect_button.setEnabled(False)
            self.connect_button.setText("Checking…")
            self.submitted.emit(key)

    def fail(self, message: str) -> None:
        self.connect_button.setEnabled(True)
        self.connect_button.setText("Connect")
        self.note.setText(message)


class Starter(QPushButton):
    """An example request in the empty state."""

    def __init__(self, text: str, theme: Theme):
        super().__init__(text)
        self._theme = theme
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)
        self.setAccessibleName(text)

    def sizeHint(self) -> QSize:
        return QSize(300, 40)

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        lit = self.underMouse() or self.hasFocus()
        if lit:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self._theme.raised))
            p.drawRoundedRect(QRectF(self.rect()), 9, 9)
        p.setPen(QColor(self._theme.text))
        p.setFont(font(16))
        shift = 12 if lit else 0
        p.drawText(
            self.rect().adjusted(shift, 0, -30, 0), Qt.AlignmentFlag.AlignVCenter, self.text()
        )
        if not lit:
            p.setPen(QColor(self._theme.line))
            p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        draw_icon(
            p,
            "arrow-up",
            self._theme.text if lit else self._theme.muted,
            QRectF(self.width() - 28, (self.height() - 16) / 2, 16, 16),
        )


class _Body(QWidget):
    """What scrolls. It says when its contents have changed size.

    An event filter would do the same, but Qt can call one while Python is deleting it.
    """

    laid_out = Signal()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self.laid_out.emit()
        return super().event(event)


class Conversation(QScrollArea):
    link = Signal(str)
    starter = Signal(str)
    speak = Signal(str)
    key_submitted = Signal(str)
    again = Signal()
    settings = Signal()
    resized = Signal()
    looked_up = Signal(object, int)  # where a sentence of an answer came from

    def __init__(self, theme: Theme):
        super().__init__()
        self.setObjectName("conversation")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._theme = theme
        self.still = False  # no moving parts, for reduced motion
        body = _Body()
        self._column = QVBoxLayout(body)
        self._column.setContentsMargins(20, 6, 16, 12)
        self._column.setSpacing(12)
        self._column.addStretch(1)
        self.setWidget(body)
        body.laid_out.connect(self.resized)
        self._reply: Reply | None = None
        self._steps: Steps | None = None
        self._waiting: Waiting | None = None
        self._empty: QWidget | None = None
        self._app: tuple[str, QPixmap | None] = ("", None)
        self.key_card: KeyCard | None = None
        self._follow = True
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(lambda low, high: bar.setValue(high) if self._follow else None)
        bar.valueChanged.connect(self._on_scroll)

    def content_height(self) -> int:
        """How tall this would like to be to show everything."""
        width = self.viewport().width() if self.viewport().width() > 100 else 460
        self._column.activate()
        tall = self._column.totalHeightForWidth(width)
        return tall if tall > 0 else self._column.totalSizeHint().height()

    def _on_scroll(self, value: int) -> None:
        self._follow = value >= self.verticalScrollBar().maximum() - 24

    def _add(self, widget: QWidget) -> None:
        self._remove_empty()
        self.set_waiting(False)
        self._column.addWidget(widget)
        self._follow = True

    def add_card(self, card: QWidget) -> None:
        """Put a chart, checklist or other card after what is there."""
        self._close_reply(tools=False)
        if self._steps is not None:
            self._steps.finish()
            self._steps = None
        self._add(card)

    def reveal(self, card: QWidget) -> None:
        """Bring a card that has changed back into view."""
        self._remove_empty()
        self._column.removeWidget(card)
        self._add(card)

    def remove(self, card: QWidget) -> None:
        if self._column.indexOf(card) >= 0:
            self._drop(card)
            if self._column.count() == 1:
                self.show_empty()

    def _drop(self, widget: QWidget | None) -> None:
        if widget is not None:
            self._column.removeWidget(widget)
            widget.setParent(None)
            widget.deleteLater()

    def _remove_empty(self) -> None:
        self._drop(self._empty)
        self._empty = None

    def set_waiting(self, on: bool) -> None:
        """Show that a reply is on its way, from the moment the question is sent."""
        if on and self._waiting is None:
            self._waiting = Waiting(self._theme, self.still)
            self._column.addWidget(self._waiting)
        elif not on and self._waiting is not None:
            self._drop(self._waiting)
            self._waiting = None

    def show_app(self, name: str, picture: QPixmap | None) -> None:
        """Keep the opening suggestions in step with the app in front."""
        if name == self._app[0]:
            return
        self._app = (name, picture)
        if self._empty is not None:
            self.show_empty()

    def show_empty(self) -> None:
        self.clear()
        name, picture = self._app
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 4, 0)
        column.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(12)
        if picture is not None:
            icon = QLabel()
            icon.setFixedSize(40, 40)
            icon.setScaledContents(True)
            icon.setPixmap(picture)
            head.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        title = QLabel(f"What do you need in {name}?" if name else "What do you need?")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        title.setFont(font(24, QFont.Weight.DemiBold))
        head.addWidget(title, 1)
        column.addLayout(head)
        column.addSpacing(10)
        for text in suggestions(name):
            button = Starter(text, self._theme)
            button.clicked.connect(lambda checked=False, t=text: self.starter.emit(t))
            column.addWidget(button)
        self._empty = box
        self._column.addWidget(box)

    def show_key_card(self) -> KeyCard:
        self.clear()
        self.key_card = KeyCard(self._theme)
        self.key_card.submitted.connect(self.key_submitted)
        self.key_card.others.connect(self.settings)
        self._add(self.key_card)
        return self.key_card

    def clear(self) -> None:
        self._reply = self._steps = self._waiting = self._empty = self.key_card = None
        while self._column.count() > 1:
            item = self._column.takeAt(1)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    @property
    def is_empty(self) -> bool:
        return self._empty is not None

    def ask(self, text: str) -> None:
        self._close_reply(tools=False)
        self._steps = None
        self._add(Question(text, self._theme))
        self.set_waiting(True)

    def add_text(self, text: str) -> None:
        if self._reply is None:
            if not text.strip():
                return
            if self._steps is not None:
                self._steps.finish()
                self._steps = None
            self._reply = Reply(self._theme)
            self._reply.answer.link.connect(self.link)
            self._reply.speak.connect(self.speak)
            self._reply.looked_up.connect(self.looked_up)
            self._add(self._reply)
        self._reply.answer.append_text(text)

    def set_telling(self, telling: Any) -> None:
        """The newest answer has sentences that can be looked up in the window."""
        if self._reply is not None:
            self._reply.set_telling(telling)

    def light(self, story: Any, number: int) -> None:
        """Tint the sentence that the lens is on."""
        for index in range(1, self._column.count()):
            item = self._column.itemAt(index)
            widget = item.widget() if item is not None else None
            if isinstance(widget, Reply):
                mine = widget.telling is not None and widget.telling.story is story
                widget.answer.light(number if mine else -1)

    def _close_reply(self, tools: bool) -> None:
        if self._reply is not None:
            self._reply.show_tools(tools)
        self._reply = None

    def finish(self, about: str = "") -> None:
        """The request is over: fold the steps and offer to copy the answer."""
        self.set_waiting(False)
        for index in range(1, self._column.count()):
            item = self._column.itemAt(index)
            widget = item.widget() if item is not None else None
            if isinstance(widget, Steps):
                widget.finish()
            elif isinstance(widget, Reply):
                newest = widget is self._reply
                widget.show_tools(newest, about if newest else "")

    def add_action(self, text: str, state: str) -> None:
        """Show a step. A running step is updated in place when it ends or moves on."""
        self._close_reply(tools=False)
        if self._steps is None:
            self._steps = Steps(self._theme)
            self._add(self._steps)
        last = self._steps.last
        if last is not None and last.state == "running":
            last.set(text, state)
        else:
            self._steps.add(text, state)
            self._follow = True
        self.set_waiting(False)
        self._steps.update()

    def notice(self, text: str) -> None:
        self._close_reply(tools=False)
        self._steps = None
        self._add(ActionLine(text, "failed", self._theme))

    def problem(self, text: str, kind: str) -> None:
        """Say what went wrong and offer what helps: another try, or the settings."""
        if kind not in ("again", "limit", "offline", "key"):
            self.notice(text)
            return
        self._close_reply(tools=True)
        self._steps = None
        settings = kind in ("key", "limit")
        card = Problem(text, "Open settings" if settings else "Try again", self._theme)

        def pressed() -> None:
            if settings:
                self.settings.emit()
            else:
                self._drop(card)
                self.again.emit()

        card.pressed.connect(pressed)
        self._add(card)

    def confirm(
        self, question: str, app: str, can_remember: bool, reply: Callable[[str], None]
    ) -> ConfirmCard:
        self._close_reply(tools=False)
        card = ConfirmCard(question, app, can_remember, self._theme)

        def answered(value: str) -> None:
            self._drop(card)
            reply(value)

        card.answered.connect(answered)
        self._add(card)
        card.yes.setFocus()
        return card

    def restyle(self, theme: Theme) -> None:
        self._theme = theme
        for index in range(1, self._column.count()):
            item = self._column.itemAt(index)
            widget = item.widget() if item is not None else None
            for target in [widget, *(widget.findChildren(Starter) if widget else [])]:
                restyle = getattr(target, "restyle", None)
                if callable(restyle):
                    restyle(theme)
