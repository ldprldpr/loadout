"""PC control window + system tray (PySide6). Runs on the main thread; the server runs in its own thread."""
from __future__ import annotations

import io
import os
import queue
# security: only to open the config folder in the OS file manager
import subprocess  # nosec B404
import sys
import threading
from typing import Any

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QFont, QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

from . import updates
from .server import VERSION, Controller

ACCENT = "#EF9F27"


def _qr_pixmap(text: str, size: int = 180) -> QPixmap:
    import qrcode
    img = qrcode.make(text, border=2, box_size=8)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    pm = QPixmap()
    pm.loadFromData(buf.getvalue(), "PNG")
    return pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


class Window(QMainWindow):
    def __init__(self, ctl: Controller, icon: QIcon) -> None:
        super().__init__()
        self.ctl = ctl
        self._url = None
        self._tray_hint_shown = False
        self._dialogs: list[QMessageBox] = []
        self.setWindowTitle("Loadout")
        self.setWindowIcon(icon)
        self.setMinimumSize(760, 440)

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 14, 18, 14)

        top = QHBoxLayout()
        title = QLabel("Loadout")
        title.setFont(QFont(title.font().family(), 18, QFont.DemiBold))
        self.pill = QLabel()
        self.pill.setStyleSheet("padding:3px 10px;border-radius:10px;font-weight:600")
        top.addWidget(title)
        st0 = ctl.status()
        self.build = QLabel((f"v{st0['version']} · " if st0["version"] != "dev" else "") + f"build {st0['build']}")
        self.build.setStyleSheet("color:gray;font-size:11px")
        self.build.setTextInteractionFlags(Qt.TextSelectableByMouse)
        top.addWidget(self.build)
        top.addSpacing(8)
        top.addWidget(self.pill)
        top.addStretch(1)
        self.err = QLabel()
        self.err.setStyleSheet("color:#E24B4A")
        top.addWidget(self.err)
        outer.addLayout(top)

        # -- update banner (hidden until a newer GitHub Release exists)
        self.upd_row = QWidget()
        ur = QHBoxLayout(self.upd_row)
        ur.setContentsMargins(10, 6, 10, 6)
        self.upd_row.setStyleSheet("background:#0F6E56;border-radius:8px;color:white")
        self.upd_lbl = QLabel()
        self.upd_lbl.setTextFormat(Qt.PlainText)
        self.upd_btn = QPushButton("Download update")
        self.upd_btn.clicked.connect(self._download_update)
        self.upd_notes = QPushButton("What’s new")
        self.upd_notes.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._upd["page"])) if self._upd and
                                       self._upd.get("page") else None)
        ur.addWidget(self.upd_lbl, 1)
        ur.addWidget(self.upd_notes)
        ur.addWidget(self.upd_btn)
        self.upd_row.hide()
        outer.addWidget(self.upd_row)
        self._upd: dict[str, Any] | None = None
        self._upd_q: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._upd_told: set[str] = set()
        self._upd_busy = False

        grid = QGridLayout()
        grid.setHorizontalSpacing(22)
        outer.addLayout(grid, 1)

        # -- connect column
        c1 = QVBoxLayout()
        c1.addWidget(self._h("Connect your phone"))
        self.qr = QLabel()
        self.qr.setFixedSize(180, 180)
        self.qr.setStyleSheet("background:white;border-radius:8px")
        c1.addWidget(self.qr)
        self.url = QLabel()
        self.url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.url.setStyleSheet("font-size:13px")
        c1.addWidget(self.url)
        tip = QLabel("First time: open the link, tap “Install the Loadout certificate”, then trust it in the phone’s settings.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:gray;font-size:11px")
        c1.addWidget(tip)
        self.fp = QLabel()
        self.fp.setWordWrap(True)
        self.fp.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.fp.setStyleSheet("color:gray;font-size:10px;font-family:Menlo,Consolas,monospace")
        c1.addWidget(self.fp)
        c1.addStretch(1)
        grid.addLayout(c1, 0, 0)

        # -- pairing column
        c2 = QVBoxLayout()
        c2.addWidget(self._h("Pairing code"))
        self.code = QLabel("––– –––")
        self.code.setFont(QFont("Menlo" if sys.platform == "darwin" else "Consolas", 34, QFont.Bold))
        c2.addWidget(self.code)
        self.bar = QProgressBar()
        self.bar.setRange(0, 60)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        c2.addWidget(self.bar)
        row = QHBoxLayout()
        self.newcode = QPushButton("New code")
        self.newcode.clicked.connect(lambda: self.ctl.pairing.rotate())
        self.reenable = QPushButton("Re-enable pairing")
        self.reenable.clicked.connect(self.ctl.enable_pairing)
        row.addWidget(self.newcode)
        row.addWidget(self.reenable)
        row.addStretch(1)
        c2.addLayout(row)
        self.pairnote = QLabel()
        self.pairnote.setWordWrap(True)
        self.pairnote.setStyleSheet("color:gray;font-size:11px")
        c2.addWidget(self.pairnote)
        c2.addStretch(1)
        grid.addLayout(c2, 0, 1)

        # -- devices column
        c3 = QVBoxLayout()
        c3.addWidget(self._h("Paired devices"))
        self.devs = QListWidget()
        c3.addWidget(self.devs, 1)
        r3 = QHBoxLayout()
        rv = QPushButton("Revoke selected")
        rv.clicked.connect(self._revoke_sel)
        ra = QPushButton("Revoke all")
        ra.clicked.connect(self._revoke_all)
        r3.addWidget(rv)
        r3.addWidget(ra)
        c3.addLayout(r3)
        grid.addLayout(c3, 0, 2)
        grid.setColumnStretch(2, 1)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        outer.addWidget(line)
        bottom = QHBoxLayout()
        self.pause_b = QPushButton("Pause")
        self.pause_b.clicked.connect(self._toggle_pause)
        self.stop_b = QPushButton("Stop server")
        self.stop_b.clicked.connect(self._toggle_stop)
        trust = QPushButton("Trust this network")
        trust.clicked.connect(self.ctl.trust_current_network)
        folder = QPushButton("Open config folder")
        folder.clicked.connect(self._open_folder)
        reload_b = QPushButton("Reload config")
        reload_b.clicked.connect(self._reload)
        for b in (self.pause_b, self.stop_b):
            bottom.addWidget(b)
        bottom.addStretch(1)
        for b in (trust, folder, reload_b):
            bottom.addWidget(b)
        outer.addLayout(bottom)

        self.tray = QSystemTrayIcon(icon, self) if QSystemTrayIcon.isSystemTrayAvailable() else None
        if self.tray:
            m = QMenu()
            m.addAction(QAction("Show Loadout", self, triggered=self.show_front))
            self.tray_pause = QAction("Pause", self, triggered=self._toggle_pause)
            m.addAction(self.tray_pause)
            m.addAction(QAction("Revoke all devices", self, triggered=self._revoke_all))
            m.addSeparator()
            m.addAction(QAction("Quit Loadout", self, triggered=self.quit))
            self.tray.setContextMenu(m)
            self.tray.setToolTip("Loadout")
            self.tray.activated.connect(lambda r: self.show_front() if r == QSystemTrayIcon.Trigger else None)
            self.tray.show()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.upd_timer = QTimer(self)
        self.upd_timer.timeout.connect(self._check_updates)
        self.upd_timer.start(6 * 3600 * 1000)
        QTimer.singleShot(8000, self._check_updates)

    # ------------------------------------------------------------------ updates
    def _check_updates(self) -> None:
        cfg = self.ctl.store.snapshot()["updates"]
        if not cfg["enabled"] or updates.parse_version(VERSION) is None:
            return  # disabled, or running from source (update with git pull)

        def work() -> None:
            try:
                self._upd_q.put(("check", updates.check(cfg["repo"], VERSION)))
            except Exception as e:  # noqa: BLE001 - offline etc.: try again next cycle
                self._upd_q.put(("check_err", str(e)))
        threading.Thread(target=work, name="loadout-update", daemon=True).start()

    def _download_update(self) -> None:
        if not self._upd or self._upd_busy:
            return
        self._upd_busy = True
        self.upd_btn.setEnabled(False)
        self.upd_btn.setText("Downloading…")
        info = dict(self._upd)

        def work() -> None:
            try:
                self._upd_q.put(("done", str(updates.download(info))))
            except Exception as e:  # noqa: BLE001
                self._upd_q.put(("fail", str(e)[:200]))
        threading.Thread(target=work, name="loadout-update-dl", daemon=True).start()

    def _drain_updates(self) -> None:
        while True:
            try:
                kind, val = self._upd_q.get_nowait()
            except queue.Empty:
                return
            if kind == "check":
                self._upd = val
                self.ctl.set_update({"v": val["version"]} if val else None)
                self.upd_row.setVisible(bool(val))
                if val:
                    self.upd_lbl.setText(f"Update available: {val['version']}  (you have v{VERSION})")
                    if val["version"] not in self._upd_told and self.tray:
                        self._upd_told.add(val["version"])
                        self.tray.showMessage("Loadout update", f"{val['version']} is available.",
                                              QSystemTrayIcon.Information, 6000)
            elif kind == "done":
                self._upd_busy = False
                self.upd_btn.setText("Downloaded ✓")
                folder = os.path.dirname(val)
                QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
                box = QMessageBox(self)
                box.setTextFormat(Qt.PlainText)
                box.setWindowTitle("Update downloaded")
                box.setText(f"Saved and verified (SHA-256 matches the release):\n{val}")
                box.setInformativeText("Quit Loadout, unzip it and replace your current Loadout with the new one. "
                                       "Your settings and paired phones are kept.")
                box.show()
            elif kind == "fail":
                self._upd_busy = False
                self.upd_btn.setEnabled(True)
                self.upd_btn.setText("Download update")
                QMessageBox.warning(self, "Update failed", val)

    def _h(self, t: str) -> QLabel:
        l = QLabel(t)
        l.setStyleSheet("font-weight:600;font-size:13px;margin-bottom:4px")
        return l

    # ------------------------------------------------------------------ refresh
    def refresh(self) -> None:
        s = self.ctl.status()
        if s["running"] and not s["paused"]:
            self.pill.setText("Running")
            self.pill.setStyleSheet("padding:3px 10px;border-radius:10px;font-weight:600;background:#1D9E75;color:white")
        elif s["running"]:
            self.pill.setText("Paused · keys disabled")
            self.pill.setStyleSheet(f"padding:3px 10px;border-radius:10px;font-weight:600;background:{ACCENT};color:#412402")
        else:
            self.pill.setText("Stopped" + (f" · {s['reason']}" if s["reason"] else ""))
            self.pill.setStyleSheet("padding:3px 10px;border-radius:10px;font-weight:600;background:#5F5E5A;color:white")
        self.err.setText(s["config_error"] or "")
        if s["url"] != self._url:
            self._url = s["url"]
            if s["url"]:
                self.qr.setPixmap(_qr_pixmap(s["url"]))
            else:
                self.qr.clear()
        self.url.setText(s["url"] or "Not listening")
        fp = s["fingerprint"]
        self.fp.setText("CA fingerprint (SHA-256):\n" + "\n".join(fp[i:i + 48] for i in range(0, len(fp), 48)))
        if s["code"]:
            self.code.setText(f"{s['code'][:3]} {s['code'][3:]}")
            self.bar.setValue(s["left"])
        else:
            self.code.setText("––– –––")
            self.bar.setValue(0)
        self.reenable.setVisible(not s["pairing_enabled"])
        self.pairnote.setText("Pairing locked after too many wrong codes." if not s["pairing_enabled"] else
                              f"{s['connected']} phone(s) connected. Codes are single-use.")
        self.pause_b.setText("Resume" if s["paused"] else "Pause")
        if self.tray:
            self.tray_pause.setText("Resume" if s["paused"] else "Pause")
        self.stop_b.setText("Stop server" if s["running"] else "Start server")
        cur = {self.devs.item(i).data(Qt.UserRole) for i in range(self.devs.count())}
        if cur != {d["id"] for d in s["devices"]}:
            self.devs.clear()
            for d in s["devices"]:
                it = QListWidgetItem(f"{d['name']}   ·   {d['ip']}   ·   seen {d['seen'][:16].replace('T', ' ')}")
                it.setData(Qt.UserRole, d["id"])
                self.devs.addItem(it)
        self._drain_requests()
        self._drain_notices()
        self._drain_updates()

    def _drain_notices(self) -> None:
        while True:
            try:
                msg = self.ctl.notices.get_nowait()
            except queue.Empty:
                return
            if self.tray:
                self.tray.showMessage("Pomodoro", msg, QSystemTrayIcon.Information, 8000)
            QApplication.beep()

    def _drain_requests(self) -> None:
        while True:
            try:
                req = self.ctl.requests.get_nowait()
            except queue.Empty:
                return
            self._ask(req)

    def _ask(self, req: dict[str, Any]) -> None:
        pair = req["kind"] == "pair"
        box = QMessageBox(self)
        box.setWindowTitle("Approve new phone?" if pair else "Approve action?")
        box.setIcon(QMessageBox.Question)
        box.setTextFormat(Qt.PlainText)  # phone-supplied names must never be rendered as Qt rich text
        box.setText(req["text"])
        box.setInformativeText("Only approve if you are holding this phone right now." if pair
                               else "This key is marked as needing approval on the PC.")
        allow = box.addButton("Allow", QMessageBox.AcceptRole)
        deny = box.addButton("Deny", QMessageBox.RejectRole)
        box.setDefaultButton(deny)  # Enter never approves by accident
        box.setEscapeButton(deny)
        box.setWindowModality(Qt.NonModal)
        box.setAttribute(Qt.WA_DeleteOnClose)
        done = {"v": False}

        def finish(ok: bool) -> None:
            if done["v"]:
                return
            done["v"] = True
            if pair:
                self.ctl.pairing.decide(req["id"], ok)
                self.ctl.audit.event("pair_decision", approved=ok)
            else:
                self.ctl.answer(req["id"], ok)
            box.close()

        box.buttonClicked.connect(lambda b: finish(b is allow))
        QTimer.singleShot(85_000 if pair else 29_000, lambda: finish(False))
        self.show_front()
        box.show()
        box.raise_()
        if self.tray:
            self.tray.showMessage("Loadout", req["text"], QSystemTrayIcon.Information, 5000)

    # ------------------------------------------------------------------ actions
    def _toggle_pause(self) -> None:
        self.ctl.set_paused(not self.ctl.paused)

    def _toggle_stop(self) -> None:
        if self.ctl.running:
            self.ctl.stop_server()
        else:
            self.ctl.start_server()

    def _revoke_sel(self) -> None:
        it = self.devs.currentItem()
        if it:
            self.ctl.revoke(it.data(Qt.UserRole))

    def _revoke_all(self) -> None:
        if QMessageBox.question(self, "Revoke all devices?", "Every paired phone will have to pair again.") == QMessageBox.Yes:
            self.ctl.revoke_all()

    def _open_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctl.dir)))

    def _reload(self) -> None:
        err = self.ctl.reload_config()
        QMessageBox.warning(self, "Config not loaded", err) if err else None

    def show_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e: Any) -> None:  # noqa: N802 - Qt override
        if self.tray:
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage("Loadout is still running", "Use the tray icon to show it or quit.",
                                      QSystemTrayIcon.Information, 4000)
        else:
            self.quit()

    def quit(self) -> None:
        self.ctl.shutdown()
        QApplication.quit()


def run_gui(ctl: Controller, icon_path: str) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Loadout")
    app.setQuitOnLastWindowClosed(False)
    icon = QIcon(icon_path)
    app.setWindowIcon(icon)
    if sys.platform == "darwin" and ctl.store.snapshot()["integrations"].get("macos_request_location", True):
        ctl.plat.request_location()  # main thread; SSID needs Location permission on macOS 14.4+
    w = Window(ctl, icon)
    w.show()
    return app.exec()
