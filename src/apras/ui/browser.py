"""Apras's own browser window. Private by construction, and separate from the user's browser."""

from __future__ import annotations

import time
from collections.abc import Callable
from urllib.parse import quote_plus

import shiboken6
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWebEngineCore import (
    QWebEngineDownloadRequest,
    QWebEnginePage,
    QWebEnginePermission,
    QWebEngineProfile,
    QWebEngineSettings,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from apras.desktop.base import BROWSER_TITLE
from apras.ui.panel import IconButton
from apras.ui.theme import font, resolve, stylesheet

LOAD_TIMEOUT = 20_000
PEEK, ENOUGH_TEXT = 220, 700


class _Page(QWebEnginePage):
    """Denies files and devices, and keeps new windows inside this one."""

    def __init__(self, profile: QWebEngineProfile, notify: Callable[[str], None]):
        super().__init__(profile)
        self._notify = notify
        self.permissionRequested.connect(self._deny)

    @staticmethod
    def _deny(permission: QWebEnginePermission) -> None:
        permission.deny()

    def chooseFiles(self, mode, old_files, accepted_types):  # type: ignore[no-untyped-def]
        self._notify("Apras’s browser cannot open your files. Use your own browser to upload.")
        return []

    def createWindow(self, kind: QWebEnginePage.WebWindowType) -> QWebEnginePage:
        return self

    def acceptNavigationRequest(self, url, kind, is_main_frame):  # type: ignore[no-untyped-def]
        return url.scheme() in ("http", "https", "about", "blob", "data") and not (
            is_main_frame and url.scheme() == "data"
        )


class Browser(QWidget):
    def __init__(self, theme_choice: str, search_url: str):
        super().__init__()
        self.search_url = search_url
        self._opening = 0
        self.setWindowTitle(BROWSER_TITLE)
        self.resize(1060, 780)
        # A profile without a storage name is off the record: cookies, cache and history stay in
        # memory and go when Apras quits.
        self._profile = QWebEngineProfile(self)
        self._profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        self._profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
        )
        self._profile.downloadRequested.connect(self._refuse_download)
        settings = self._profile.settings()
        attribute = QWebEngineSettings.WebAttribute
        for name, value in (
            (attribute.LocalContentCanAccessFileUrls, False),
            (attribute.LocalContentCanAccessRemoteUrls, False),
            (attribute.JavascriptCanAccessClipboard, False),
            (attribute.ScreenCaptureEnabled, False),
            (attribute.PluginsEnabled, False),
            (attribute.FullScreenSupportEnabled, True),
        ):
            settings.setAttribute(name, value)

        self.view = QWebEngineView()
        self.page = _Page(self._profile, self._say)
        self.view.setPage(self.page)
        self.back = IconButton("arrow-left", "Back", 34)
        self.forward = IconButton("arrow-right", "Forward", 34)
        self.reload = IconButton("rotate-cw", "Reload", 34)
        self.address = QLineEdit()
        self.address.setPlaceholderText("Search or enter an address")
        self.address.setAccessibleName("Address")
        self.address.returnPressed.connect(self._go)
        self.note = QLabel("Private. Forgotten when Apras quits.")
        self.note.setProperty("muted", True)
        self.note.setFont(font(14))
        self.back.clicked.connect(self.view.back)
        self.forward.clicked.connect(self.view.forward)
        self.reload.clicked.connect(self.view.reload)
        QShortcut(QKeySequence.StandardKey.Close, self, self.close)
        QShortcut(QKeySequence("Ctrl+L"), self, self.address.selectAll)
        QShortcut(QKeySequence.StandardKey.Refresh, self, self.view.reload)

        bar = QHBoxLayout()
        bar.setContentsMargins(12, 10, 16, 10)
        bar.setSpacing(6)
        for widget in (self.back, self.forward, self.reload):
            bar.addWidget(widget)
        bar.addWidget(self.address, 1)
        bar.addSpacing(8)
        bar.addWidget(self.note)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(self.view, 1)

        self.view.urlChanged.connect(self._show_url)
        self.view.titleChanged.connect(self._show_title)
        self.apply_theme(theme_choice)

    def apply_theme(self, choice: str) -> None:
        theme = resolve(choice)
        self.setStyleSheet(stylesheet(theme) + f"Browser {{ background: {theme.body}; }}")
        for button in (self.back, self.forward, self.reload):
            button.theme = theme
            button.update()

    def _show_url(self, url: QUrl) -> None:
        if not self.address.hasFocus():
            self.address.setText("" if url.scheme() == "about" else url.toDisplayString())

    def _show_title(self, title: str) -> None:
        self.setWindowTitle(f"{title} – {BROWSER_TITLE}" if title else BROWSER_TITLE)

    def _say(self, text: str) -> None:
        self.note.setText(text)
        QTimer.singleShot(6000, lambda: self.note.setText("Private. Forgotten when Apras quits."))

    def _refuse_download(self, download: QWebEngineDownloadRequest) -> None:
        download.cancel()
        self._say("Apras’s browser does not download files.")

    def _go(self) -> None:
        text = self.address.text().strip()
        if not text:
            return
        self.view.setFocus()
        if "://" in text or ("." in text and " " not in text):
            self.view.load(QUrl.fromUserInput(text))
        else:
            self.view.load(self._search(text))

    def _search(self, query: str) -> QUrl:
        return QUrl(self.search_url.replace("{query}", quote_plus(query)))

    # For the agent. Both run on the interface thread and report back once.

    def open(self, query: str, url: str, done: Callable[[str], None]) -> None:
        target = self._search(query) if query else QUrl(url)
        if target.scheme() not in ("http", "https"):
            done("Nothing was opened: the address is not a web page.")
            return
        self._opening += 1
        this, before = self._opening, self.view.url()
        started, seen = time.monotonic(), 0

        def finish(ok: bool = True) -> None:
            if this != self._opening:
                return
            self._opening += 1
            self.view.loadFinished.disconnect(finish)
            title = self.view.title() or target.host()
            done(title if ok else f"{title} did not finish loading")

        # Adverts and trackers can keep a page "loading" long after its text is there to read.
        def peek() -> None:
            if this == self._opening:
                if self.view.url() != before and self.view.url().scheme().startswith("http"):
                    self.page.toPlainText(weigh)
                else:
                    QTimer.singleShot(PEEK, peek)

        def weigh(text: str) -> None:
            nonlocal seen
            if this != self._opening:
                return
            enough = len(text) >= ENOUGH_TEXT and len(text) < seen * 1.05
            if enough and time.monotonic() - started > 0.5:
                finish()
                return
            seen = len(text)
            QTimer.singleShot(PEEK, peek)

        self.view.loadFinished.connect(finish)
        QTimer.singleShot(LOAD_TIMEOUT, lambda: finish(False))
        QTimer.singleShot(PEEK, peek)
        self.show()
        self.raise_()
        self.activateWindow()
        self.view.setFocus()
        self.view.load(target)

    def read(self, done: Callable[[str], None]) -> None:
        if not self.isVisible() or self.view.url().scheme() not in ("http", "https"):
            done("No page is open in Apras's browser.")
            return
        started, answered = time.monotonic(), False

        def got(text: str) -> None:
            nonlocal answered
            if answered:
                return
            if len(text.strip()) < 200 and time.monotonic() - started < 2.5:
                QTimer.singleShot(400, lambda: self.page.toPlainText(got))
                return
            answered = True
            done(f"{self.view.title()}\n{self.view.url().toString()}\n\n{text}")

        self.page.toPlainText(got)

    def forget(self) -> None:
        """Clear everything this window holds in memory."""
        self.view.stop()
        self.view.setUrl(QUrl("about:blank"))
        self.view.history().clear()
        self._profile.cookieStore().deleteAllCookies()
        self._profile.clearHttpCache()
        self.hide()

    def shutdown(self) -> None:
        """Pages must go before their profile, or Qt complains at exit."""
        self.view.setPage(None)  # type: ignore[arg-type]
        shiboken6.delete(self.page)
