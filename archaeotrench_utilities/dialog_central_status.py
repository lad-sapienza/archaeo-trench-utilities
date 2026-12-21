"""Trench status and soft lock in the central repository (PROTOTYPE dialog).

The lock is informative: it never blocks publishing or downloading, it tells
colleagues who is working on the trench. Taking someone else's lock asks first.
"""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from .compat import BTN_CLOSE, BTN_ROLE_ACTION, HORIZONTAL, MSGBOX_NO, MSGBOX_YES
from . import central
from .central_widgets import ConnectionBar


class CentralStatusDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("ArchaeoTrench — Trench status and lock")
        self.setMinimumWidth(520)
        self._gpkg = self._find_gpkg()
        self._build_ui()
        if self._gpkg and self._bar.connection():
            self._refresh()

    @staticmethod
    def _find_gpkg() -> str | None:
        from qgis.core import QgsProject
        from .context import _find_gpkg_path
        return _find_gpkg_path(QgsProject.instance())

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._trench = QLineEdit(central.project_trench(self._gpkg) if self._gpkg else "")
        form.addRow("Trench:", self._trench)
        self._note = QLineEdit()
        self._note.setPlaceholderText("optional note shown to colleagues, e.g. 'surveying until Friday'")
        form.addRow("Note:", self._note)
        layout.addLayout(form)
        self._bar = ConnectionBar(self._iface, self)
        self._bar.changed.connect(self._update_enabled)
        layout.addWidget(self._bar)

        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        self._text.setMinimumHeight(170)
        layout.addWidget(self._text)

        hint = QLabel("The lock is a notice for colleagues: it does not prevent anyone "
                      "from publishing or downloading.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(BTN_CLOSE, HORIZONTAL, self)
        self._btn_refresh = buttons.addButton("Refresh", BTN_ROLE_ACTION)
        self._btn_take = buttons.addButton("Take trench", BTN_ROLE_ACTION)
        self._btn_release = buttons.addButton("Release trench", BTN_ROLE_ACTION)
        self._btn_refresh.clicked.connect(self._refresh)
        self._btn_take.clicked.connect(self._on_take)
        self._btn_release.clicked.connect(self._on_release)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_enabled()

    def _update_enabled(self):
        if hasattr(self, "_btn_refresh"):
            ok = bool(self._bar.connection())
            for b in (self._btn_refresh, self._btn_take, self._btn_release):
                b.setEnabled(ok)

    # ------------------------------------------------------------------

    def _args(self):
        trench = self._trench.text().strip()
        if not trench:
            QMessageBox.warning(self, "Input required", "Please enter the trench code.")
            return None
        conn = self._bar.connection()
        if not conn:
            QMessageBox.warning(self, "Connection", "Choose the PostgreSQL connection in Settings → Central repository.")
            return None
        return trench, conn

    def _refresh(self):
        a = self._args()
        if not a:
            return
        trench, conn = a
        try:
            st = central.trench_status(trench, conn)
        except central.CentralError as e:
            self._text.setPlainText("Cannot read the status: %s" % e)
            return
        lines = ["Trench %s%s" % (trench, (" — site %s" % st["site"]) if st.get("site") else "")]
        if st.get("ctx_pattern"):
            lines.append("Context numbering: %s" % st["ctx_pattern"])
        if st["revision"]:
            lines.append("Central revision %s, published by %s on %s" % (
                st["revision"], st.get("published_by"), str(st.get("published_at"))[:16].replace("T", " ")))
        else:
            lines.append("Nothing published yet.")
        if self._gpkg:
            try:
                ls = central.local_state(self._gpkg)
                lines.append("This GeoPackage: based on revision %d, %s" % (
                    ls["base_revision"],
                    "local changes not published" if ls["dirty"] else "no local changes"))
                if st["revision"] > ls["base_revision"]:
                    lines.append("→ a newer central revision exists: download it before publishing.")
            except Exception as e:
                lines.append("This GeoPackage: cannot read (%s)" % e)
        lock = st.get("lock")
        if not lock:
            lines.append("Lock: free")
        elif lock.get("mine"):
            lines.append("Lock: held by you since %s" % str(lock["held_at"])[:16].replace("T", " "))
        else:
            lines.append("Lock: %s" % central.lock_text(lock))
        lines.append("Connected as %s · central schema %s" % (st.get("current_user"), st.get("schema_version")))
        self._text.setPlainText("\n".join(lines))

    def _on_take(self, force=False):
        a = self._args()
        if not a:
            return
        trench, conn = a
        try:
            res = central.take_trench(trench, conn, force=force, note=self._note.text().strip() or None)
        except central.CentralError as e:
            if e.code == "ATU_LOCKED" and not force:
                ans = QMessageBox.question(
                    self, "Take over?", "%s\n\nTake the trench anyway? They will see you took it." % e,
                    MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
                if ans == MSGBOX_YES:
                    return self._on_take(True)
                return
            QMessageBox.warning(self, "Take trench", str(e))
            return
        if res.get("previous_holder"):
            QMessageBox.information(self, "Take trench", "Taken over from %s." % res["previous_holder"])
        self._refresh()

    def _on_release(self, force=False):
        a = self._args()
        if not a:
            return
        trench, conn = a
        try:
            central.release_trench(trench, conn, force=force)
        except central.CentralError as e:
            if e.code == "ATU_LOCKED" and not force:
                ans = QMessageBox.question(
                    self, "Release anyway?", "%s\n\nRelease their lock anyway?" % e,
                    MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
                if ans == MSGBOX_YES:
                    return self._on_release(True)
                return
            QMessageBox.warning(self, "Release trench", str(e))
            return
        self._refresh()
