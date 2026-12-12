"""Dark and light "cockpit" style sheets."""
from __future__ import annotations

PALETTES = {
    "dark": dict(bg="#0e141a", panel="#151e27", raised="#1d2935", border="#2c3d4d",
                 text="#dbe6ef", muted="#8398ab", accent="#35c07a", accent_text="#05180e",
                 select="#24465c", warn="#e6a23c", bad="#e4605a"),
    "light": dict(bg="#eef1f4", panel="#ffffff", raised="#f3f6f9", border="#c9d2dc",
                  text="#17222d", muted="#5a6b7b", accent="#0f6aa8", accent_text="#ffffff",
                  select="#cfe4f4", warn="#a4650a", bad="#b3261e"),
}

_QSS = """
QWidget {{ background: {bg}; color: {text}; font-family: "Segoe UI"; font-size: 10pt; }}
QLabel {{ background: transparent; }}
#header, #footer {{ background: {panel}; }}
#header {{ border-bottom: 2px solid {accent}; }}
#footer {{ border-top: 1px solid {border}; }}
#appTitle {{ font-family: "Bahnschrift"; font-size: 17pt; letter-spacing: 1px; }}
#pageTitle {{ font-family: "Bahnschrift"; font-size: 16pt; }}
#hint, #status {{ color: {muted}; }}
#warning {{ color: {warn}; }}
QListWidget, QTreeWidget, QTableWidget, QPlainTextEdit, QScrollArea, QLineEdit, QComboBox {{
    background: {panel}; border: 1px solid {border}; border-radius: 5px; }}
QLineEdit, QComboBox {{ padding: 4px 8px; min-height: 20px; }}
QComboBox QAbstractItemView {{ background: {panel}; selection-background-color: {select};
    selection-color: {text}; }}
#steps {{ background: {panel}; border: none; border-right: 1px solid {border};
    border-radius: 0; font-family: "Bahnschrift"; font-size: 11pt; outline: 0; }}
#steps::item {{ padding: 11px 14px; }}
#steps::item:selected {{ background: {select}; color: {text}; border-left: 4px solid {accent}; }}
QTreeWidget::item, QTableWidget::item, QListWidget::item {{ padding: 3px; }}
QTreeWidget::item:selected, QTableWidget::item:selected, QListWidget::item:selected {{
    background: {select}; color: {text}; }}
QHeaderView::section {{ background: {raised}; color: {muted}; border: none;
    border-bottom: 1px solid {border}; padding: 6px; }}
QPushButton {{ background: {raised}; border: 1px solid {border}; border-radius: 5px;
    padding: 6px 16px; }}
QPushButton:hover {{ border-color: {accent}; }}
QPushButton:checked {{ background: {select}; border: 1px solid {accent}; }}
QPushButton:disabled {{ color: {muted}; border-color: {border}; }}
QPushButton#primary {{ background: {accent}; color: {accent_text}; font-weight: 600; border: none; }}
QPushButton#primary:disabled {{ background: {raised}; color: {muted}; }}
QProgressBar {{ background: {raised}; border: 1px solid {border}; border-radius: 5px;
    text-align: center; max-height: 16px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 4px; }}
QPlainTextEdit {{ font-family: Consolas; font-size: 9pt; }}
QToolTip {{ background: {raised}; color: {text}; border: 1px solid {border}; }}
"""


def stylesheet(name: str) -> str:
    return _QSS.format(**PALETTES.get(name, PALETTES["dark"]))


def colour(theme: str, key: str) -> str:
    return PALETTES.get(theme, PALETTES["dark"])[key]
