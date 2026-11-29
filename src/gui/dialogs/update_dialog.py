#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
MODULE: update_dialog.py
ROLE: GUI Dialog & Background Worker
DESCRIPTION:
Update checker worker thread and notification dialog for new releases.
"""

import os
import sys
import threading
import subprocess
import tempfile
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QWidget, QScrollArea
)

import config
from gui.components.mixins import FramelessWindowMixin, _BaseDialog, _HAS_QFRAMELESS
from gui.components.titlebar import CustomTitleBar
from gui.utils import _txt, _center_on_screen, fit_dialog_to_screen, get_vector_pixmap


def load_curated_release_notes(raw_fallback: str = "") -> str:
    """Loads clean release notes from src/config/release_notes.json without version keys.
    Format: {"changes": ["item 1", "item 2", ...]}
    Falls back to raw_fallback (e.g. from GitHub release body) if json file is missing or empty.
    """
    import json
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cand_paths = [
        os.path.join(base_dir, "config", "release_notes.json"),
        os.path.join(base_dir, "src", "config", "release_notes.json"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config", "release_notes.json"),
    ]
    for p in cand_paths:
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                items = []
                if isinstance(data, list):
                    items = data
                elif isinstance(data, dict):
                    items = data.get("changes") or data.get("notes") or []
                if items:
                    lines = []
                    for it in items:
                        s = str(it).strip()
                        if s:
                            if not s.startswith("-") and not s.startswith("•"):
                                lines.append(f"- {s}")
                            elif s.startswith("•"):
                                lines.append(f"- {s.lstrip('•').strip()}")
                            else:
                                lines.append(s)
                    if lines:
                        return "\n".join(lines)
            except Exception:
                pass
    return (raw_fallback or "").strip()


class UpdateCheckThread(QThread):
    """
    Stdlib-only background worker that checks GitHub (with GitLab fallback)
    for a newer release of BadWords.

    Signals
    -------
    update_available(str, str, str, str)
        Emitted when a newer version is detected.
        Args: (latest_version, github_release_url, gitlab_release_url, release_notes)
    """
    update_available = Signal(str, str, str, str)

    _cached_result: tuple | None = None
    _checked: bool = False
    _lock = None

    _GH_API  = "https://api.github.com/repos/veritus-git/BadWords/releases/latest"
    _GL_API  = "https://gitlab.com/api/v4/projects/78101072/releases"
    _GH_PAGE = "https://github.com/veritus-git/BadWords/releases/latest"
    _GL_PAGE = "https://gitlab.com/badwords/BadWords/-/releases"

    def __init__(self, current_version: str, parent=None):
        super().__init__(parent)
        self._current = current_version

    @staticmethod
    def _parse_version(tag: str):
        # INVARIANT: pre-release suffixes (e.g. "4.2.0-beta") sort BELOW the final release
        # ("4.2.0") so the stable build is always offered to beta users.
        import re
        tag = tag.strip().lstrip('v').lstrip('V')
        m = re.match(r'^(\d+(?:\.\d+)*)(?:[-_.+]?([A-Za-z].*))?$', tag)
        if not m:
            return (0,)
        nums = [int(x) for x in m.group(1).split('.')]
        while len(nums) < 3:
            nums.append(0)
        return tuple(nums) + ((-1,) if m.group(2) else (0,))

    @staticmethod
    def _fetch_json(url: str, timeout: int = 8):
        import urllib.request, json, ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()
        req = urllib.request.Request(url, headers={"User-Agent": "BadWords-UpdateCheck/1.0"})
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return json.loads(resp.read().decode('utf-8'))

    def run(self):
        from osdoc import log_info, log_error

        if UpdateCheckThread._lock is None:
            UpdateCheckThread._lock = threading.Lock()

        current_tuple = self._parse_version(self._current)

        if UpdateCheckThread._checked:
            cached = UpdateCheckThread._cached_result
            if cached:
                latest_display, gh_page, gl_page, release_notes = cached
                if self._parse_version(latest_display) > current_tuple:
                    log_info(f"[UpdateCheck] (cached) New version available: {latest_display}")
                    self.update_available.emit(latest_display, gh_page, gl_page, release_notes)
                else:
                    log_info(f"[UpdateCheck] (cached) Already up-to-date ({self._current}).")
            else:
                log_info("[UpdateCheck] (cached) No version info available.")
            return

        with UpdateCheckThread._lock:
            if UpdateCheckThread._checked:
                cached = UpdateCheckThread._cached_result
                if cached:
                    latest_display, gh_page, gl_page, release_notes = cached
                    if self._parse_version(latest_display) > current_tuple:
                        log_info(f"[UpdateCheck] (cached/lock) New version available: {latest_display}")
                        self.update_available.emit(latest_display, gh_page, gl_page, release_notes)
                    else:
                        log_info(f"[UpdateCheck] (cached/lock) Already up-to-date ({self._current}).")
                return

            latest_tag = None
            release_notes = ""
            try:
                data = self._fetch_json(self._GH_API)
                latest_tag = data.get("tag_name", "").strip()
                release_notes = data.get("body", "").strip()
                log_info(f"[UpdateCheck] GitHub latest tag: {latest_tag!r}")
            except Exception as e:
                log_error(f"[UpdateCheck] GitHub API failed: {e}")

            if not latest_tag:
                try:
                    data = self._fetch_json(self._GL_API)
                    if isinstance(data, list) and data:
                        latest_tag = data[0].get("tag_name", "").strip()
                        release_notes = data[0].get("description", "").strip()
                    elif isinstance(data, dict):
                        latest_tag = data.get("tag_name", "").strip()
                        release_notes = data.get("description", "").strip()
                    if latest_tag:
                        log_info(f"[UpdateCheck] GitLab latest tag: {latest_tag!r}")
                except Exception as e:
                    log_error(f"[UpdateCheck] GitLab API failed: {e}")

            UpdateCheckThread._checked = True

            if not latest_tag:
                log_error("[UpdateCheck] Could not retrieve latest version from any source.")
                UpdateCheckThread._cached_result = None
                return

            latest_tuple   = self._parse_version(latest_tag)
            latest_display = latest_tag.lstrip('vV')

            popup_notes = load_curated_release_notes(release_notes)

            if latest_tuple > current_tuple:
                log_info(f"[UpdateCheck] New version available: {latest_display} (current: {self._current})")
                UpdateCheckThread._cached_result = (latest_display, self._GH_PAGE, self._GL_PAGE, popup_notes)
                self.update_available.emit(latest_display, self._GH_PAGE, self._GL_PAGE, popup_notes)
            else:
                log_info(f"[UpdateCheck] Already up-to-date ({self._current}).")
                UpdateCheckThread._cached_result = None


class UpdateNotifyDialog(FramelessWindowMixin, _BaseDialog):
    """Custom frameless update-notification dialog."""
    _UPDATE_SCRIPT    = 'https://raw.githubusercontent.com/veritus-git/BadWords/main/setupfiles/updater.py'
    _UPDATE_SCRIPT_GL = 'https://gitlab.com/badwords/BadWords/-/raw/main/setupfiles/updater.py'

    _update_done = Signal(bool, str)

    def __init__(self, parent, lang: str, current_ver: str, latest_ver: str,
                 gh_url: str, gl_url: str, is_win: bool, is_mac: bool,
                 install_dir: str, release_notes: str = ""):
        super().__init__(parent)
        self._lang    = lang
        self._engine  = getattr(parent, 'engine', None)
        self._is_mac  = is_mac
        self._is_win  = is_win
        self._gh_url  = gh_url
        self._install_dir = install_dir
        self._release_notes = load_curated_release_notes(release_notes)
        release_notes = self._release_notes

        self._update_done.connect(self._on_update_done)

        self.frameless_init(is_popup=True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        self.setStyleSheet(f"""
            QDialog {{ background-color: {config.BG_COLOR}; }}
            #MainInnerFrame {{
                background-color: {config.BG_COLOR};
                border: 1px solid #2e2e2e;
                border-radius: 0px;
            }}
            QLabel {{ color: {config.FG_COLOR}; background: transparent; font-family: "{config.UI_FONT_NAME}"; }}
            QLabel#lbl_title  {{ font-size: {config.FS_PX(15)}px; font-weight: bold; }}
            QLabel#lbl_sub    {{ font-size: {config.FS_PX(10)}px; color: #999; }}
            QLabel#lbl_status {{ font-size: {config.FS_PX(10)}px; color: #888; font-style: italic; }}
            #ver_frame {{
                background-color: #101010;
                border: 1px solid #1e1e1e;
                border-radius: {config.S(8)}px;
            }}
            QPushButton {{
                background-color: {config.BTN_GHOST_BG};
                color: {config.BTN_FG};
                padding: {config.S(7)}px {config.S(20)}px;
                border-radius: {config.S(5)}px;
                min-width: {config.S(90)}px;
                font-weight: bold;
                font-family: "{config.UI_FONT_NAME}";
                font-size: {config.FS_PX(10)}px;
            }}
            QPushButton:hover    {{ background-color: {config.BTN_GHOST_ACTIVE}; }}
            QPushButton:disabled {{ color: #444; background-color: #181818; }}
            QPushButton#btn_primary           {{ background-color: {config.BTN_BG}; }}
            QPushButton#btn_primary:hover     {{ background-color: {config.BTN_ACTIVE}; }}
            QPushButton#btn_primary:disabled  {{ background-color: #1a2e1a; color: #3a5a3a; }}
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.inner_frame = QFrame(self)
        self.inner_frame.setObjectName("MainInnerFrame")
        outer.addWidget(self.inner_frame)

        root = QVBoxLayout(self.inner_frame)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._tb = CustomTitleBar(self, lang, parent=self.inner_frame)
        if _HAS_QFRAMELESS and getattr(self, '_is_win', False) and hasattr(self, 'setTitleBar'):
            self.setTitleBar(self._tb)
        self._tb.btn_min.hide()
        self._tb.btn_max.hide()
        root.addWidget(self._tb)

        body_wrap = QWidget(self.inner_frame)
        body_wrap.setObjectName("UpdateBodyWrap")
        body = QVBoxLayout(body_wrap)
        body.setContentsMargins(config.S(28), config.S(20), config.S(28), config.S(24))
        body.setSpacing(config.S(12))

        scroll = QScrollArea(self.inner_frame)
        scroll.setObjectName("UpdateScroll")
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # INVARIANT: Scope scroll/wrapper rules by #ObjectName so child button QSS is never wiped transparent.
        scroll.setStyleSheet(
            "QScrollArea#UpdateScroll, QWidget#UpdateBodyWrap {"
            " background: transparent; border: none; }"
        )
        scroll.setWidget(body_wrap)
        root.addWidget(scroll, 1)

        lbl_title = QLabel(_txt(lang, 'update_notify_title'))
        lbl_title.setObjectName("lbl_title")
        body.addWidget(lbl_title)

        lbl_sub = QLabel(_txt(lang, 'update_notify_sub'))
        lbl_sub.setObjectName("lbl_sub")
        body.addWidget(lbl_sub)

        body.addSpacing(config.S(6))

        ver_frame = QFrame()
        ver_frame.setObjectName("ver_frame")
        ver_layout = QHBoxLayout(ver_frame)
        ver_layout.setContentsMargins(config.S(24), config.S(16), config.S(24), config.S(16))
        ver_layout.setSpacing(0)

        def _ver_col(label_txt, ver_txt, ver_color):
            col = QVBoxLayout()
            col.setSpacing(config.S(4))
            col.setAlignment(Qt.AlignCenter)
            lbl = QLabel(label_txt)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet(f"color: #777; font-size: {config.FS_PX(9)}px; letter-spacing: 1px;")
            val = QLabel(ver_txt)
            val.setAlignment(Qt.AlignCenter)
            val.setStyleSheet(f"color: {ver_color}; font-size: {config.FS_PX(22)}px; font-weight: bold;")
            col.addWidget(lbl)
            col.addWidget(val)
            return col

        body.addWidget(ver_frame)
        ver_layout.addStretch(1)
        ver_layout.addLayout(_ver_col(
            _txt(lang, 'update_notify_lbl_current'), current_ver, "#777"
        ))

        lbl_arrow = QLabel()
        lbl_arrow.setPixmap(get_vector_pixmap("arrow_right", size=config.S(22), color="#666666"))
        lbl_arrow.setFixedWidth(config.S(84))
        lbl_arrow.setStyleSheet("background: transparent; border: none;")
        lbl_arrow.setAlignment(Qt.AlignCenter)
        ver_layout.addWidget(lbl_arrow)

        ver_layout.addLayout(_ver_col(
            _txt(lang, 'update_notify_lbl_latest'), latest_ver, "#39ff7a"
        ))
        ver_layout.addStretch(1)

        if release_notes:
            from PySide6.QtWidgets import QTextEdit
            notes_card = QFrame()
            notes_card.setStyleSheet(f"""
                QFrame {{
                    background-color: #121212;
                    border: 1px solid #222222;
                    border-radius: {config.S(6)}px;
                }}
            """)
            notes_layout = QVBoxLayout(notes_card)
            notes_layout.setContentsMargins(config.S(14), config.S(10), config.S(14), config.S(10))
            notes_layout.setSpacing(config.S(6))

            lbl_hdr = QLabel(_txt(lang, 'update_notify_notes_title', default="Release Notes / Update Message:"))
            lbl_hdr.setStyleSheet(f"color: #888; font-size: {config.FS_PX(9)}px; font-weight: bold; background: transparent; border: none;")
            notes_layout.addWidget(lbl_hdr)

            te_notes = QTextEdit()
            te_notes.setReadOnly(True)
            te_notes.setPlainText(release_notes)
            te_notes.setMinimumHeight(config.S(56))
            te_notes.setMaximumHeight(config.S(220))
            te_notes.setStyleSheet(f"""
                QTextEdit {{
                    background-color: transparent;
                    color: #dcdcdc;
                    border: none;
                    font-size: {config.FS_PX(10)}px;
                    line-height: 1.4;
                    selection-background-color: #2ea043;
                }}
            """)
            notes_layout.addWidget(te_notes)
            body.addWidget(notes_card)

        self._lbl_status = QLabel("")
        self._lbl_status.setObjectName("lbl_status")
        self._lbl_status.setWordWrap(True)
        self._lbl_status.hide()
        body.addWidget(self._lbl_status)

        body.addSpacing(config.S(8))

        btn_row = QHBoxLayout()

        self._btn_cancel = QPushButton(_txt(lang, 'update_notify_btn_cancel'))
        self._btn_cancel.setCursor(Qt.PointingHandCursor)
        self._btn_cancel.clicked.connect(self.close)
        btn_row.addWidget(self._btn_cancel)

        btn_row.addStretch()

        self._btn_dismiss = QPushButton(_txt(lang, 'update_notify_btn_dismiss'))
        self._btn_dismiss.setCursor(Qt.PointingHandCursor)
        self._btn_dismiss.clicked.connect(self._on_dismiss)
        btn_row.addWidget(self._btn_dismiss)

        btn_row.addSpacing(config.S(8))

        self._btn_primary = QPushButton(_txt(lang, 'update_notify_btn_update'))
        self._btn_primary.setObjectName("btn_primary")
        self._btn_primary.setCursor(Qt.PointingHandCursor)
        self._btn_primary.clicked.connect(self._on_update_now)

        btn_row.addWidget(self._btn_primary)
        body.addLayout(btn_row)

        fit_dialog_to_screen(self, config.S(640), config.S(460), reference_window=self.parentWidget())

    def _on_update_now(self):
        self._btn_primary.setEnabled(False)
        self._btn_primary.setText(_txt(self._lang, 'update_notify_updating'))
        self._btn_dismiss.setEnabled(False)
        self._lbl_status.setText(_txt(self._lang, 'update_notify_wait'))
        self._lbl_status.setStyleSheet(f"color: #888; font-style: italic; font-size: {config.FS_PX(10)}px;")
        self._lbl_status.show()
        fit_dialog_to_screen(self, config.S(640), config.S(460), reference_window=self.parentWidget())

        url_primary  = self._UPDATE_SCRIPT
        url_fallback = self._UPDATE_SCRIPT_GL

        def _worker():
            tmp_script = None
            try:
                import urllib.request, ssl
                try:
                    import certifi
                    ctx = ssl.create_default_context(cafile=certifi.where())
                except Exception:
                    ctx = ssl.create_default_context()

                script_content = None
                for url in (url_primary, url_fallback):
                    try:
                        with urllib.request.urlopen(url, timeout=20, context=ctx) as resp:
                            script_content = resp.read()
                        break
                    except Exception:
                        continue

                if not script_content:
                    self._update_done.emit(False, "Could not download update script from GitHub or GitLab.")
                    return

                fd, tmp_script = tempfile.mkstemp(suffix='.py', prefix='bw_update_')
                with os.fdopen(fd, 'wb') as f:
                    f.write(script_content)

                sp_kwargs = {}
                if self._is_win:
                    sp_kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= getattr(subprocess, 'STARTF_USESHOWWINDOW', 1)
                    si.wShowWindow = getattr(subprocess, 'SW_HIDE', 0)
                    sp_kwargs['startupinfo'] = si
                    venv_py = os.path.join(self._install_dir, 'venv', 'Scripts', 'pythonw.exe')
                    if not os.path.isfile(venv_py):
                        venv_py = os.path.join(self._install_dir, 'venv', 'Scripts', 'python.exe')
                else:
                    venv_py = os.path.join(self._install_dir, 'venv', 'bin', 'python3')

                if not os.path.isfile(venv_py):
                    venv_py = sys.executable

                result = subprocess.run(
                    [venv_py, tmp_script, '--install-dir', self._install_dir],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    encoding='utf-8', errors='replace',
                    timeout=600,
                    **sp_kwargs
                )

                from osdoc import log_info
                for line in (result.stdout or '').splitlines():
                    log_info(f'[Updater] {line}')

                if result.returncode == 0:
                    self._update_done.emit(True, "")
                else:
                    self._update_done.emit(False, f"Exit code {result.returncode}")

            except subprocess.TimeoutExpired:
                self._update_done.emit(False, "Timeout (>10 min) — update may still be running.")
            except Exception as e:
                self._update_done.emit(False, str(e))
            finally:
                if tmp_script and os.path.exists(tmp_script):
                    try: os.remove(tmp_script)
                    except Exception: pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_done(self, success: bool, error_msg: str):
        from osdoc import log_info, log_error
        if success:
            log_info("[UpdateCheck] Auto-update completed successfully.")
            self._lbl_status.setText(_txt(self._lang, 'update_notify_success'))
            self._lbl_status.setStyleSheet(f"color: #39ff7a; font-size: {config.FS_PX(10)}px; font-style: normal;")
            self._btn_primary.hide()
            self._btn_dismiss.setText(_txt(self._lang, 'btn_close'))
            self._btn_dismiss.clicked.disconnect()
            self._btn_dismiss.clicked.connect(self.accept)
            self._btn_dismiss.setEnabled(True)
        else:
            log_error(f"[UpdateCheck] Auto-update failed: {error_msg}")
            try:
                from startup.crash_report import is_technical_update_error, send_nonfatal_technical_report
                if is_technical_update_error(error_msg):
                    send_nonfatal_technical_report(
                        "Updater failure (dialog)",
                        error_msg,
                        extra_context={"target_version": self._latest_ver, "current_version": self._current_ver},
                    )
            except Exception:
                pass
            self._lbl_status.setText(_txt(self._lang, 'update_notify_failed'))
            self._lbl_status.setStyleSheet(f"color: #ed4245; font-size: {config.FS_PX(10)}px; font-style: normal;")
            self._btn_primary.setText(_txt(self._lang, 'update_notify_win_btn'))
            self._btn_primary.clicked.disconnect()
            self._btn_primary.clicked.connect(lambda: self._open_url(self._gh_url))
            self._btn_primary.setEnabled(True)
            self._btn_dismiss.setEnabled(True)
        fit_dialog_to_screen(self, config.S(640), config.S(460), reference_window=self.parentWidget())

    def _on_dismiss(self):
        self.reject()

    def closeEvent(self, event):
        if hasattr(self, '_dwm_cloak'):
            self._dwm_cloak(True)
        event.accept()

    @staticmethod
    def _open_url(url: str):
        import webbrowser
        webbrowser.open(url)
