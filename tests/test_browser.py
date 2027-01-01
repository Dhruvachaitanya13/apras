"""Apras's own browser, with a local site."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from conftest import wait_for

pytest.importorskip("PySide6.QtWebEngineWidgets")


class Site(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/file.zip":
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", "attachment; filename=file.zip")
            self.end_headers()
            self.wfile.write(b"PK")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<title>Iris</title><h1>An iris controls light.</h1>")

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def site() -> Any:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def browser(qt: Any, site: str) -> Any:
    from apras.ui.browser import Browser

    browser = Browser("dark", "https://duckduckgo.com/?q={query}")
    yield browser
    browser.close()
    browser.shutdown()
    wait_for(qt, lambda: False, 0.2)


def test_opens_and_reads_a_page(qt: Any, browser: Any, site: str) -> None:
    titles: list[str] = []
    browser.open("", site, titles.append)
    assert wait_for(qt, lambda: bool(titles), 30)
    assert titles == ["Iris"] and browser.windowTitle() == "Iris – Apras Browser"
    pages: list[str] = []
    browser.read(pages.append)
    assert wait_for(qt, lambda: bool(pages), 10) and "An iris controls light." in pages[0]


def test_profile_is_off_the_record_and_searches_are_encoded(browser: Any) -> None:
    assert browser._profile.isOffTheRecord()
    assert browser._search("a&b c").toString() == "https://duckduckgo.com/?q=a%26b+c"


def test_files_are_neither_downloaded_nor_offered(qt: Any, browser: Any, site: str) -> None:
    browser.open("", site, lambda t: None)
    browser.view.load(site + "/file.zip")
    assert wait_for(qt, lambda: "does not download" in browser.note.text(), 15)
    assert browser.page.chooseFiles(None, [], []) == []


def test_refuses_addresses_that_are_not_web_pages(browser: Any) -> None:
    said: list[str] = []
    browser.open("", "file:///etc/passwd", said.append)
    assert said and "Nothing was opened" in said[0]
