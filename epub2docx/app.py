"""
       /)  /)
      ( ^.^ )    Bunny Book Breaker
      (")_(")    EPUB to Markdown / DOCX Converter

A cute and adorable batch EPUB converter with a bunny theme!
"""

import html
import os
import sys
import random
import threading
import traceback
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject
from PyQt6.QtGui import QColor, QFont, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QProgressBar,
    QLineEdit,
)

from epub2docx.converter import convert_batch, find_epubs
from epub2docx.title_resolver import is_ocr_available


# ── Bunny Theme Colors ───────────────────────────────────────────────

COLORS = {
    "bg": "#FFF5F5",
    "frame_bg": "#FFE4E6",
    "button": "#F9A8D4",
    "button_hover": "#F472B6",
    "button_pressed": "#EC4899",
    "accent": "#FDA4AF",
    "text": "#831843",
    "text_light": "#BE185D",
    "white": "#FFFFFF",
    "success": "#86EFAC",
    "success_text": "#065F46",
    "error": "#FCA5A5",
    "error_text": "#991B1B",
}

# ── Bunny Image Paths ────────────────────────────────────────────────

PICS_DIR = Path(__file__).parent.parent / "pics"

BUNNY_IMAGES = {
    "idle": PICS_DIR / "basebun.png",
    "working": PICS_DIR / "workbub.png",
    "happy": PICS_DIR / "winbun.png",
    "chomp": PICS_DIR / "chompbun.png",
    "error": PICS_DIR / "madbun.png",
    "shock": PICS_DIR / "shockbun.png",
    "sleepy": PICS_DIR / "sleepbun.png",
    "speak": PICS_DIR / "speakbun.png",
    "yawn": PICS_DIR / "yawnbun.png",
}

BUNNY_IMG_HEIGHT = 140

# How long the bunny waits before settling down, and before nodding off
SETTLE_MS = 8_000
NAP_MS = 120_000

SLEEPY_MESSAGES = [
    "*zzz* ...chapter... nom... *zzz*",
    "*dreaming of a well-formed table of contents*",
    "Shhh. The bunny is napping.",
]

IDLE_MESSAGES = [
    "Hop hop! Ready to break some books!",
    "Welcome to my cozy book-breaking burrow!",
    "*wiggles nose* Got EPUBs? I'll munch 'em into chapters!",
    "Your friendly neighborhood book-breaking bunny!",
    "Ready to nibble through your library!",
]

WORKING_MESSAGES = [
    "*nibble nibble* Chewing through pages...",
    "*munch munch* Breaking chapters apart...",
    "Hopping through the pages!",
    "*busy bunny noises* Almost there...",
    "Nom nom nom... tasty chapters!",
]

SUCCESS_MESSAGES = [
    "Yay! All done! *happy bunny dance*",
    "Your books are ready! *wiggles tail*",
    "Conversion complete! Time for a carrot break!",
    "*happy nose wiggles* All books broken!",
    "Hop-pily converted!",
]

ERROR_MESSAGES = [
    "*sad bunny noises*",
    "Oh no! Something went wrong...",
    "*flops ears* That didn't work...",
]


# ── Converter Signals ────────────────────────────────────────────────

class ConverterSignals(QObject):
    log_message = pyqtSignal(str, str)  # text, level
    book_started = pyqtSignal(str, int, int)  # name, index, total
    book_done = pyqtSignal(str, bool)  # name, success
    batch_done = pyqtSignal(int, int, int, bool)  # total, succeeded, failed, cancelled


def _on_background(pixmap: QPixmap) -> QPixmap:
    """Melt a picture's white background into the window's pink."""
    blended = QPixmap(pixmap.size())
    blended.fill(QColor(COLORS["bg"]))
    painter = QPainter(blended)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return blended


# ── Main Window ──────────────────────────────────────────────────────

class BunnyBookBreakerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Bunny Book Breaker")
        self.resize(620, 860)
        self.setMinimumSize(520, 760)

        self._signals = ConverterSignals()
        self._signals.log_message.connect(self._on_log)
        self._signals.book_started.connect(self._on_book_started)
        self._signals.book_done.connect(self._on_book_done)
        self._signals.batch_done.connect(self._on_batch_done)

        self._cancel_event = threading.Event()
        self._worker_thread = None
        self._running = False
        self._total_books = 0

        # Decode and scale each bunny once — not per book
        self._bunny_pixmaps = {}
        for state, path in BUNNY_IMAGES.items():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self._bunny_pixmaps[state] = _on_background(pixmap.scaledToHeight(
                    BUNNY_IMG_HEIGHT, Qt.TransformationMode.SmoothTransformation
                ))

        self._build_ui()
        self._apply_theme()
        # One timer at a time: whatever the bunny does next cancels the last
        # thing it was going to do.
        self._bunny_timer = QTimer(self)
        self._bunny_timer.setSingleShot(True)
        self._bunny_next = None
        self._bunny_timer.timeout.connect(self._bunny_due)
        self._set_idle()
        self._set_bunny_image("speak")

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(8)
        layout.setContentsMargins(20, 15, 20, 15)

        # ── Bunny Header ──
        header = QWidget()
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(2)

        self._bunny_label = QLabel()
        self._bunny_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._bunny_label.setFixedHeight(BUNNY_IMG_HEIGHT + 10)
        header_layout.addWidget(self._bunny_label)

        title = QLabel("Bunny Book Breaker")
        title.setFont(QFont("Georgia", 22, QFont.Weight.Bold))
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(title)

        subtitle = QLabel("EPUB to Markdown / DOCX Chapter Converter")
        subtitle.setFont(QFont("Georgia", 11))
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setProperty("class", "subtitle")
        header_layout.addWidget(subtitle)

        self._message_label = QLabel("")
        self._message_label.setFont(QFont("Georgia", 10))
        self._message_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message_label.setProperty("class", "cute-message")
        self._message_label.setWordWrap(True)
        header_layout.addWidget(self._message_label)

        layout.addWidget(header)

        # ── Separator ──
        sep = QFrame()
        sep.setObjectName("separator")
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFixedHeight(2)
        layout.addWidget(sep)

        # ── Folder Selection ──
        folder_frame = QWidget()
        folder_frame.setProperty("class", "section-frame")
        folder_layout = QVBoxLayout(folder_frame)
        folder_layout.setContentsMargins(12, 10, 12, 10)
        folder_layout.setSpacing(6)

        folder_title = QLabel("Book Folder")
        folder_title.setFont(QFont("Georgia", 11, QFont.Weight.Bold))
        folder_layout.addWidget(folder_title)

        folder_row = QHBoxLayout()
        self._folder_input = QLineEdit()
        self._folder_input.setPlaceholderText("Choose a folder full of EPUBs...")
        self._folder_input.setFont(QFont("Georgia", 10))
        self._folder_input.setReadOnly(True)
        folder_row.addWidget(self._folder_input)

        browse_btn = QPushButton("Browse...")
        browse_btn.setProperty("class", "accent-btn")
        browse_btn.setFixedWidth(110)
        browse_btn.clicked.connect(self._browse)
        folder_row.addWidget(browse_btn)

        folder_layout.addLayout(folder_row)
        layout.addWidget(folder_frame)

        # ── Options ──
        opts_frame = QWidget()
        opts_frame.setProperty("class", "section-frame")
        opts_layout = QVBoxLayout(opts_frame)
        opts_layout.setContentsMargins(12, 10, 12, 10)
        opts_layout.setSpacing(6)

        opts_title = QLabel("Options")
        opts_title.setFont(QFont("Georgia", 11, QFont.Weight.Bold))
        opts_layout.addWidget(opts_title)

        self._ocr_cb = QCheckBox("Attempt OCR for image-based chapter titles")
        self._ocr_cb.setFont(QFont("Georgia", 10))
        self._ocr_cb.setChecked(True)
        opts_layout.addWidget(self._ocr_cb)

        if not is_ocr_available():
            self._ocr_cb.setChecked(False)
            self._ocr_cb.setEnabled(False)
            ocr_note = QLabel("  (Install tesseract-ocr for OCR support)")
            ocr_note.setFont(QFont("Georgia", 9))
            ocr_note.setProperty("class", "subtitle")
            opts_layout.addWidget(ocr_note)

        self._images_cb = QCheckBox(
            "Keep illustrations — save them beside the chapters, named "
            "from their captions"
        )
        self._images_cb.setFont(QFont("Georgia", 10))
        self._images_cb.setChecked(True)
        opts_layout.addWidget(self._images_cb)

        self._dry_run_cb = QCheckBox(
            "Dry run — just show what would happen, write nothing"
        )
        self._dry_run_cb.setFont(QFont("Georgia", 10))
        opts_layout.addWidget(self._dry_run_cb)

        fmt_row = QHBoxLayout()
        fmt_label = QLabel("Output format:")
        fmt_label.setFont(QFont("Georgia", 10))
        fmt_row.addWidget(fmt_label)
        self._format_combo = QComboBox()
        self._format_combo.setFont(QFont("Georgia", 10))
        for text, value in (
            ("Markdown (.md)", "md"),
            ("Word (.docx)", "docx"),
            ("Both", "both"),
        ):
            self._format_combo.addItem(text, value)
        fmt_row.addWidget(self._format_combo)
        fmt_row.addStretch()
        opts_layout.addLayout(fmt_row)

        layout.addWidget(opts_frame)

        # ── Start Button ──
        self._start_btn = QPushButton("Start Converting!")
        self._start_btn.setFont(QFont("Georgia", 16, QFont.Weight.Bold))
        self._start_btn.setMinimumHeight(65)
        self._start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._start_btn.setProperty("class", "start-btn")
        self._start_btn.clicked.connect(self._start)
        layout.addWidget(self._start_btn)

        # ── Progress ──
        progress_frame = QWidget()
        progress_layout = QVBoxLayout(progress_frame)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.setSpacing(4)

        self._progress_label = QLabel("")
        self._progress_label.setFont(QFont("Georgia", 10))
        self._progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._progress_label.setProperty("class", "status")
        progress_layout.addWidget(self._progress_label)

        self._progress_bar = QProgressBar()
        self._progress_bar.setFixedHeight(22)
        self._progress_bar.setTextVisible(True)
        self._progress_bar.setValue(0)
        progress_layout.addWidget(self._progress_bar)

        layout.addWidget(progress_frame)

        # ── Log Output ──
        log_header = QHBoxLayout()
        log_title = QLabel("Conversion Log")
        log_title.setFont(QFont("Georgia", 11, QFont.Weight.Bold))
        log_header.addWidget(log_title)

        log_header.addStretch()

        clear_btn = QPushButton("Clear")
        clear_btn.setProperty("class", "small-btn")
        clear_btn.clicked.connect(lambda: self._log_view.clear())
        log_header.addWidget(clear_btn)

        layout.addLayout(log_header)

        self._log_view = QTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setFont(QFont("Consolas", 9))
        self._log_view.setPlaceholderText(
            "*sniff sniff* No conversions yet...\n"
            "Pick a folder and let me at those books!"
        )
        layout.addWidget(self._log_view, 1)

        # ── Footer ──
        footer = QLabel("Made with love and carrots")
        footer.setFont(QFont("Georgia", 8))
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.setProperty("class", "footer")
        layout.addWidget(footer)

    def _apply_theme(self):
        self.setStyleSheet(f"""
            QMainWindow, QWidget {{
                background-color: {COLORS['bg']};
                color: {COLORS['text']};
            }}
            QLabel {{
                color: {COLORS['text']};
                background: transparent;
            }}
            QLabel[class="subtitle"] {{
                color: {COLORS['text_light']};
                font-style: italic;
            }}
            QLabel[class="cute-message"] {{
                color: {COLORS['text_light']};
            }}
            QLabel[class="footer"] {{
                color: {COLORS['accent']};
                font-style: italic;
            }}
            QLabel[class="status"] {{
                color: {COLORS['text_light']};
                padding: 4px;
            }}

            QWidget[class="section-frame"] {{
                background-color: {COLORS['frame_bg']};
                border-radius: 8px;
            }}

            QFrame#separator {{
                background-color: {COLORS['accent']};
                border: none;
            }}

            QLineEdit {{
                background-color: {COLORS['white']};
                color: {COLORS['text']};
                border: 2px solid {COLORS['accent']};
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 10pt;
            }}
            QLineEdit:focus {{
                border-color: {COLORS['button_hover']};
            }}

            QComboBox {{
                background-color: {COLORS['white']};
                color: {COLORS['text']};
                border: 2px solid {COLORS['accent']};
                border-radius: 6px;
                padding: 4px 10px;
                font-family: Georgia;
                font-size: 10pt;
                min-width: 140px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {COLORS['white']};
                color: {COLORS['text']};
                selection-background-color: {COLORS['frame_bg']};
            }}

            QPushButton {{
                background-color: {COLORS['button']};
                color: {COLORS['text']};
                border: none;
                border-radius: 6px;
                padding: 8px 16px;
                font-family: Georgia;
                font-size: 10pt;
            }}
            QPushButton:hover {{
                background-color: {COLORS['button_hover']};
            }}
            QPushButton:pressed {{
                background-color: {COLORS['button_pressed']};
            }}
            QPushButton:disabled {{
                background-color: {COLORS['frame_bg']};
                color: {COLORS['accent']};
            }}

            QPushButton[class="accent-btn"] {{
                background-color: {COLORS['button']};
                font-weight: bold;
            }}

            QPushButton[class="small-btn"] {{
                background-color: {COLORS['white']};
                border: 1px solid {COLORS['accent']};
                padding: 4px 10px;
                font-size: 9pt;
            }}
            QPushButton[class="small-btn"]:hover {{
                background-color: {COLORS['frame_bg']};
            }}

            QPushButton[class="start-btn"] {{
                background-color: {COLORS['button']};
                border: 3px solid {COLORS['button_hover']};
                border-radius: 12px;
                font-size: 16pt;
            }}
            QPushButton[class="start-btn"]:hover {{
                background-color: {COLORS['button_hover']};
                color: white;
            }}
            QPushButton[class="start-btn"]:pressed {{
                background-color: {COLORS['button_pressed']};
            }}

            QTextEdit {{
                background-color: {COLORS['white']};
                color: {COLORS['text']};
                border: 2px solid {COLORS['accent']};
                border-radius: 8px;
                padding: 8px;
                font-size: 9pt;
            }}

            QCheckBox {{
                background: transparent;
                color: {COLORS['text']};
                spacing: 6px;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border: 2px solid {COLORS['accent']};
                border-radius: 4px;
                background-color: {COLORS['white']};
            }}
            QCheckBox::indicator:checked {{
                background-color: {COLORS['button']};
                border-color: {COLORS['button_hover']};
            }}
            QCheckBox::indicator:disabled {{
                background-color: {COLORS['frame_bg']};
            }}

            QProgressBar {{
                border: 2px solid {COLORS['accent']};
                border-radius: 8px;
                background-color: {COLORS['white']};
                text-align: center;
                font-family: Georgia;
                font-size: 9pt;
                color: {COLORS['text']};
            }}
            QProgressBar::chunk {{
                background-color: {COLORS['button']};
                border-radius: 6px;
            }}
        """)

    # ── Bunny Image ────────────────────────────────────────────────────

    def _set_bunny_image(self, state: str):
        pixmap = self._bunny_pixmaps.get(state) or self._bunny_pixmaps.get("idle")
        if pixmap is not None:
            self._bunny_label.setPixmap(pixmap)
        else:
            self._bunny_label.setText(f"[{state}]")

    def _later(self, milliseconds: int, action):
        self._bunny_next = action
        self._bunny_timer.start(milliseconds)

    def _bunny_due(self):
        if self._bunny_next and not self._running:
            self._bunny_next()

    def _set_idle(self):
        if self._running:
            return
        self._set_bunny_image("idle")
        self._message_label.setText(random.choice(IDLE_MESSAGES))
        self._progress_label.setText("")
        self._later(NAP_MS, self._nap)

    def _nap(self):
        self._set_bunny_image("sleepy")
        self._message_label.setText(random.choice(SLEEPY_MESSAGES))

    # ── Folder Browse ─────────────────────────────────────────────────

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select folder containing EPUB files"
        )
        if folder:
            self._folder_input.setText(folder)
            epubs = find_epubs(folder)
            count = len(epubs)
            if count:
                self._message_label.setText(
                    f"*sniff sniff* Found {count} book{'s' if count != 1 else ''}!"
                )
                self._set_bunny_image("shock" if count > 10 else "speak")
                self._later(NAP_MS, self._nap)
            else:
                self._message_label.setText("No EPUBs found in that burrow...")
                self._set_bunny_image("yawn")

    # ── Start / Cancel ────────────────────────────────────────────────

    def _start(self):
        if self._running:
            self._cancel_event.set()
            self._start_btn.setText("Cancelling...")
            self._start_btn.setEnabled(False)
            self._message_label.setText("*flattens ears* Stopping...")
            return

        folder = self._folder_input.text().strip()
        if not folder or not os.path.isdir(folder):
            self._set_bunny_image("error")
            self._message_label.setText(random.choice(ERROR_MESSAGES))
            self._progress_label.setText("Please select a valid folder first!")
            self._progress_label.setStyleSheet(f"color: {COLORS['error_text']};")
            self._later(3000, self._set_idle)
            return

        epubs = find_epubs(folder)
        if not epubs:
            self._set_bunny_image("yawn")
            self._message_label.setText("No EPUBs in there... *yawns*")
            return

        self._running = True
        self._bunny_timer.stop()
        self._cancel_event.clear()
        self._total_books = len(epubs)
        self._start_btn.setText("Cancel")
        self._progress_bar.setMaximum(self._total_books)
        self._progress_bar.setValue(0)
        self._set_bunny_image("chomp")
        self._message_label.setText(random.choice(WORKING_MESSAGES))

        # Read widget state here, on the GUI thread — the worker must not
        # touch Qt widgets.
        self._worker_thread = threading.Thread(
            target=self._run_conversion,
            args=(folder, self._ocr_cb.isChecked(),
                  self._dry_run_cb.isChecked(), self._format_combo.currentData(),
                  self._images_cb.isChecked()),
            daemon=True,
        )
        self._worker_thread.start()

    def _run_conversion(self, folder: str, ocr_enabled: bool,
                        dry_run: bool, output_format: str, extract_images: bool = True):
        signals = self._signals

        def on_progress(msg):
            signals.log_message.emit(msg, "info")

        def on_book_start(path, index, total):
            signals.book_started.emit(Path(path).stem, index, total)

        def on_book_done(path, success):
            signals.book_done.emit(Path(path).stem, success)

        result = {"total": 0, "succeeded": 0, "failed": 0, "cancelled": False}
        try:
            result = convert_batch(
                root_folder=folder,
                ocr_enabled=ocr_enabled,
                dry_run=dry_run,
                output_format=output_format,
                extract_images=extract_images,
                on_progress=on_progress,
                on_book_start=on_book_start,
                on_book_done=on_book_done,
                cancel_check=lambda: self._cancel_event.is_set(),
            )
        except Exception:
            signals.log_message.emit(
                f"FATAL: conversion crashed:\n{traceback.format_exc()}", "error"
            )
        finally:
            # Always emit, or the window is stuck on "Cancelling..." forever
            signals.batch_done.emit(
                result["total"],
                result["succeeded"],
                result["failed"],
                result.get("cancelled", False),
            )

    # ── Signal Handlers ───────────────────────────────────────────────

    def _on_log(self, text: str, level: str):
        color_map = {
            "info": COLORS["text"],
            "warn": COLORS["text_light"],
            "error": COLORS["error_text"],
        }
        color = color_map.get(level, COLORS["text"])
        self._log_view.append(
            f'<span style="color:{color}">{html.escape(text)}</span>'
        )
        scrollbar = self._log_view.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _on_book_started(self, name: str, index: int, total: int):
        self._progress_label.setText(f"{name}  ({index + 1} of {total})")
        self._progress_label.setStyleSheet(f"color: {COLORS['text_light']};")
        states = ["chomp", "working", "chomp", "working"]
        self._set_bunny_image(states[index % len(states)])
        self._message_label.setText(random.choice(WORKING_MESSAGES))

    def _on_book_done(self, name: str, success: bool):
        val = self._progress_bar.value()
        self._progress_bar.setValue(val + 1)
        if not success:
            self._on_log(f"PROBLEM: {name} did not convert cleanly.", "error")

    def _on_batch_done(self, total: int, succeeded: int, failed: int, cancelled: bool):
        self._running = False
        self._start_btn.setText("Start Converting!")
        self._start_btn.setEnabled(True)

        if cancelled:
            self._set_bunny_image("yawn")
            self._message_label.setText("*yawns* Stopped early. Maybe next time!")
        elif failed == 0:
            self._set_bunny_image("happy")
            self._message_label.setText(random.choice(SUCCESS_MESSAGES))
        elif not succeeded:
            self._set_bunny_image("error")
            self._message_label.setText(random.choice(ERROR_MESSAGES))
        else:
            self._set_bunny_image("shock")
            self._message_label.setText(
                f"Done, but {failed} book{'s' if failed != 1 else ''} had issues!"
            )

        status = f"Complete: {succeeded}/{total} succeeded"
        if failed:
            status += f", {failed} failed"
        if cancelled:
            status += " (cancelled)"
        self._progress_label.setText(status)
        self._progress_label.setStyleSheet(f"color: {COLORS['success_text']};")

        self._later(SETTLE_MS, self._set_idle)

    def closeEvent(self, event):
        # Ask the worker to stop and give it a moment, so we don't tear
        # down Qt while it is mid-book.
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._cancel_event.set()
            self._worker_thread.join(timeout=3)
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Bunny Book Breaker")
    app.setStyle("Fusion")

    window = BunnyBookBreakerWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
