"""Publish trench to the central PostGIS repository (PROTOTYPE dialog)."""

from __future__ import annotations

from pathlib import Path

from qgis.PyQt.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from .compat import BTN_CLOSE, BTN_ROLE_ACCEPT, BTN_ROLE_ACTION, HORIZONTAL, MSGBOX_NO, MSGBOX_YES
from . import central
from .central_widgets import ConnectionBar


class CentralPublishDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("ArchaeoTrench — Publish trench to central repository")
        self.setMinimumWidth(560)
        self._gpkg = self._find_gpkg()
        self._build_ui()
        self._refresh_state()

    # ------------------------------------------------------------------

    @staticmethod
    def _find_gpkg() -> str | None:
        from qgis.core import QgsProject
        from .context import _find_gpkg_path
        return _find_gpkg_path(QgsProject.instance())

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._gpkg_label = QLabel(self._gpkg or "No trench GeoPackage in the current project")
        self._gpkg_label.setWordWrap(True)
        form.addRow("GeoPackage:", self._gpkg_label)

        self._trench = QLineEdit(central.project_trench(self._gpkg) if self._gpkg else "")
        self._trench.setPlaceholderText("trench code as registered centrally, e.g. T23")
        form.addRow("Trench:", self._trench)

        layout.addLayout(form)
        self._bar = ConnectionBar(self._iface, self)
        self._bar.changed.connect(self._update_enabled)
        layout.addWidget(self._bar)

        self._state = QLabel("")
        self._state.setWordWrap(True)
        layout.addWidget(self._state)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMinimumHeight(160)
        layout.addWidget(self._log)

        buttons = QDialogButtonBox(BTN_CLOSE, HORIZONTAL, self)
        self._btn_check = buttons.addButton("Check", BTN_ROLE_ACTION)
        self._btn_publish = buttons.addButton("Publish", BTN_ROLE_ACCEPT)
        self._btn_check.clicked.connect(self._on_check)
        self._btn_publish.clicked.connect(self._on_publish)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_enabled()

    def _update_enabled(self):
        if not hasattr(self, "_btn_check"):
            return
        ok = bool(self._gpkg and self._bar.connection())
        for b in (self._btn_check, self._btn_publish):
            b.setEnabled(ok)

    # ------------------------------------------------------------------

    def _refresh_state(self):
        if not self._gpkg:
            return
        try:
            st = central.local_state(self._gpkg)
        except Exception as e:
            self._state.setText("Cannot read the GeoPackage: %s" % e)
            return
        last = st["last_publish_at"] or "never"
        self._state.setText(
            "%d features · based on central revision %d · last published: %s · %s" % (
                st["n_features"], st["base_revision"], last,
                "local changes not published" if st["dirty"] else "no local changes"))

    def _say(self, text: str):
        self._log.appendPlainText(text)
        QApplication.processEvents()

    def _params(self):
        trench = self._trench.text().strip()
        conn = self._bar.connection()
        if not conn:
            QMessageBox.warning(self, "Connection", "Choose the PostgreSQL connection in Settings → Central repository.")
            return None
        if not trench:
            QMessageBox.warning(self, "Input required", "Please enter the trench code.")
            return None
        return trench, conn

    def _unsaved_edits(self) -> list[str]:
        from qgis.core import QgsProject, QgsVectorLayer
        out = []
        for lyr in QgsProject.instance().mapLayers().values():
            if (isinstance(lyr, QgsVectorLayer) and lyr.source().split("|")[0] == self._gpkg
                    and lyr.isEditable() and lyr.isModified()):
                out.append(lyr.name())
        return out

    def _on_check(self):
        p = self._params()
        if not p:
            return
        trench, conn = p
        from . import central_precheck
        self._log.clear()
        self._say("Checking %s …" % Path(self._gpkg).name)
        pattern = None
        try:
            status = central.trench_status(trench, conn)
            pattern = status.get("ctx_pattern")
            if status.get("lock") and not status["lock"].get("mine"):
                self._say("Note: the trench is %s." % central.lock_text(status["lock"]))
        except central.CentralError as e:
            self._say("Central checks skipped: %s" % e)
        foreign = {}
        try:
            foreign = central.context_conflicts(trench, central_precheck.local_contexts(self._gpkg), conn)
        except central.CentralError as e:
            self._say("Context numbers on the server not checked: %s" % e)
        problems = central_precheck.check_geopackage(self._gpkg, trench, pattern, foreign)
        if problems:
            self._say("%d problem(s) — fix them, then check again:" % len(problems))
            for line in central_precheck.format_problems(problems, 200):
                self._say("  " + line)
        else:
            self._say("No problems found: ready to publish.")

    def _on_publish(self):
        p = self._params()
        if not p:
            return
        trench, conn = p
        edits = self._unsaved_edits()
        if edits:
            QMessageBox.warning(
                self, "Unsaved edits",
                "Save or discard the edits first in: %s" % ", ".join(edits))
            return
        self._log.clear()
        self._say("Publishing %s …" % trench)
        self._btn_publish.setEnabled(False)
        try:
            self._publish(trench, conn, force=False)
        finally:
            self._btn_publish.setEnabled(True)
            self._refresh_state()

    def _publish(self, trench, conn, force, new_server=False):
        try:
            res = central.publish_trench(self._gpkg, trench, conn, force=force,
                                         accept_new_server=new_server)
        except central.CentralError as e:
            if e.code == "ATU_OTHER_SERVER" and not new_server:
                ans = QMessageBox.question(
                    self, "Different server?", "%s\n\nPublish to the new server?" % e,
                    MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
                if ans == MSGBOX_YES:
                    return self._publish(trench, conn, force, True)
                self._say("Cancelled: %s" % e)
                return
            if e.code == "ATU_REVISION_CONFLICT" and not force:
                ans = QMessageBox.question(
                    self, "Publish anyway?",
                    "%s\n\nPublish anyway and overwrite %s's work?" % (
                        e, e.detail.get("published_by", "the other person")),
                    MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
                if ans == MSGBOX_YES:
                    self._say("Publishing anyway …")
                    return self._publish(trench, conn, True, new_server)
                self._say("Cancelled: %s" % e)
                return
            if e.code == "ATU_PRECHECK":
                self._say(str(e))
                return
            self._say("Not published: %s" % e)
            if e.code is None:
                self._say("Nothing was written; you can retry.")
            return
        self._say(central.summarize_counts(res))
