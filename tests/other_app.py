"""A small mail window for end-to-end tests. It prints one line for everything done to it."""

from __future__ import annotations

import json
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QScrollArea, QWidget


def report(**fields: object) -> None:
    print(json.dumps(fields), flush=True)


class Mail(QWidget):
    def __init__(self, title: str, x: int, color: str) -> None:
        super().__init__()
        self.setWindowTitle(title)
        self.setGeometry(x, 60, 600, 500)
        self.setStyleSheet(f"Mail {{ background: {color}; }}")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.field = QLineEdit(self)
        self.field.setGeometry(60, 100, 480, 40)
        self.field.textChanged.connect(lambda text: report(text=text))
        self.field.returnPressed.connect(lambda: report(returned=self.field.text()))
        self.send = QPushButton("Send", self)
        self.send.setGeometry(420, 160, 120, 40)
        self.send.clicked.connect(lambda: report(sent=self.field.text()))
        self.area = QScrollArea(self)
        self.area.setGeometry(60, 230, 480, 220)
        long = QLabel("\n".join(f"Line {n}" for n in range(200)))
        long.setMargin(8)
        self.area.setWidget(long)
        self.area.verticalScrollBar().valueChanged.connect(lambda v: report(scrolled=v))


def main() -> None:
    title, x, color = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    app = QApplication([title])
    app.setApplicationName(title)
    window = Mail(title, x, color)
    window.show()
    report(ready=title)
    app.exec()


if __name__ == "__main__":
    main()
