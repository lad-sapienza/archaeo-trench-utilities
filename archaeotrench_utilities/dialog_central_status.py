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
from . import central_section
from .central_widgets import ConnectionBar, TargetPicker


class CentralStatusDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("ArchaeoTrench — Status and lock")
        self.setMinimumWidth(520)
        self._picker = TargetPicker(iface, self)
        self._gpkg = self._picker.gpkg()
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
        self._picker.changed.connect(self._on_target)
        form.addRow("Unit:", self._picker)
        self._trench = QLineEdit()
        form.addRow("Trench:", self._trench)
        self._fill_trench()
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
        self._btn_take = buttons.addButton("Take lock", BTN_ROLE_ACTION)
        self._btn_release = buttons.addButton("Release lock", BTN_ROLE_ACTION)
        self._btn_refresh.clicked.connect(self._refresh)
        self._btn_take.clicked.connect(self._on_take)
        self._btn_release.clicked.connect(self._on_release)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_enabled()

    def _fill_trench(self):
        if self._picker.is_section():
            self._trench.setText(self._picker.trench() or "")
            self._trench.setReadOnly(True)
        else:
            self._trench.setReadOnly(False)
            self._trench.setText(central.project_trench(self._gpkg) if self._gpkg else "")

    def _on_target(self):
        self._gpkg = self._picker.gpkg()
        self._fill_trench()
        if self._gpkg and self._bar.connection():
            self._refresh()
        else:
            self._text.clear()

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
        if self._picker.is_section():
            return self._refresh_section(trench, conn)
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

    def _refresh_section(self, trench, conn):
        section = self._picker.section()
        try:
            st = central_section.section_status(trench, section, conn)
        except central.CentralError as e:
            self._text.setPlainText("Cannot read the status: %s" % e)
            return
        lines = ["Section %s of trench %s" % (section, trench)]
        if st.get("sec_pattern"):
            lines.append("Section names of this trench: %s" % st["sec_pattern"])
        if not st.get("registered"):
            lines.append("Not registered yet: the first publish (or lock) registers it.")
        elif st["revision"]:
            lines.append("Central revision %s, published by %s on %s" % (
                st["revision"], st.get("published_by"), str(st.get("published_at"))[:16].replace("T", " ")))
        else:
            lines.append("Nothing published yet.")
        if self._gpkg:
            try:
                ls = central_section.local_state(self._gpkg)
                lines.append("This GeoPackage: based on revision %d, %s" % (
                    ls["base_revision"],
                    "local changes not published" if ls["dirty"] else "no local changes"))
                if st["revision"] > ls["base_revision"]:
                    lines.append("→ a newer central revision exists: download it before publishing.")
            except Exception as e:  # noqa: BLE001
                lines.append("This GeoPackage: cannot read (%s)" % e)
        lock = st.get("lock")
        if not lock:
            lines.append("Lock: free")
        elif lock.get("mine"):
            lines.append("Lock: held by you since %s" % str(lock["held_at"])[:16].replace("T", " "))
        else:
            lines.append("Lock: %s" % central.lock_text(lock))
        lines.append("Connected as %s · central section schema %s" % (st.get("current_user"), st.get("schema_version")))
        self._text.setPlainText("\n".join(lines))

    def _on_take(self, force=False):
        a = self._args()
        if not a:
            return
        trench, conn = a
        try:
            note = self._note.text().strip() or None
            if self._picker.is_section():
                res = central_section.take_section(trench, self._picker.section(), conn, force=force, note=note)
            else:
                res = central.take_trench(trench, conn, force=force, note=note)
        except central.CentralError as e:
            if e.code in ("ATU_LOCKED", "ATU_SECTION_LOCKED") and not force:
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
            if self._picker.is_section():
                central_section.release_section(trench, self._picker.section(), conn, force=force)
            else:
                central.release_trench(trench, conn, force=force)
        except central.CentralError as e:
            if e.code in ("ATU_LOCKED", "ATU_SECTION_LOCKED") and not force:
                ans = QMessageBox.question(
                    self, "Release anyway?", "%s\n\nRelease their lock anyway?" % e,
                    MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
                if ans == MSGBOX_YES:
                    return self._on_release(True)
                return
            QMessageBox.warning(self, "Release trench", str(e))
            return
        self._refresh()
