"""Publish trench to the central PostGIS repository (PROTOTYPE dialog)."""

from __future__ import annotations

from pathlib import Path

from qgis.PyQt.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from .compat import BTN_CLOSE, BTN_ROLE_ACCEPT, BTN_ROLE_ACTION, HORIZONTAL, MSGBOX_NO, MSGBOX_YES
from . import central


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

        row = QHBoxLayout()
        self._conn = QComboBox()
        names = central.list_connections()
        self._conn.addItems(names)
        saved = central.get_connection_name()
        if saved in names:
            self._conn.setCurrentText(saved)
        row.addWidget(self._conn, 1)
        btn_test = QPushButton("Test")
        btn_test.clicked.connect(self._on_test)
        row.addWidget(btn_test)
        form.addRow("PostgreSQL connection:", row)
        layout.addLayout(form)

        if not names:
            hint = QLabel("No PostgreSQL connection saved in QGIS: create one in "
                          "Data Source Manager → PostgreSQL, then reopen this dialog.")
            hint.setWordWrap(True)
            layout.addWidget(hint)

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
        for b in (self._btn_check, self._btn_publish):
            b.setEnabled(bool(self._gpkg and names))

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
        conn = self._conn.currentText()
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

    def _on_test(self):
        conn = self._conn.currentText()
        try:
            v = central.central_schema_version(conn)
        except central.CentralError as e:
            QMessageBox.warning(self, "Connection", str(e))
            return
        central.set_connection_name(conn)
        local = None
        if self._gpkg:
            from .deploy import read_setting
            local = read_setting(self._gpkg, "template_version")
        from . import git_manager
        meta = central.central_meta(conn)
        commit = ""
        if meta.get("template_commit"):
            commit = "\nCentral template commit: %s (yours: %s)" % (
                meta["template_commit"], git_manager.get_head_hash() or "unknown")
        QMessageBox.information(
            self, "Connection",
            "Connected. Central schema version: %s\nThis GeoPackage: %s%s%s" % (
                v, local or "unknown", commit,
                "" if v == local else "\n\nThey differ: run Sync from template first."))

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
        problems = central_precheck.check_geopackage(self._gpkg, trench, pattern)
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
        central.set_connection_name(conn)
        self._log.clear()
        self._say("Publishing %s …" % trench)
        self._btn_publish.setEnabled(False)
        try:
            self._publish(trench, conn, force=False)
        finally:
            self._btn_publish.setEnabled(True)
            self._refresh_state()

    def _publish(self, trench, conn, force):
        try:
            res = central.publish_trench(self._gpkg, trench, conn, force=force)
        except central.CentralError as e:
            if e.code == "ATU_REVISION_CONFLICT" and not force:
                ans = QMessageBox.question(
                    self, "Publish anyway?",
                    "%s\n\nPublish anyway and overwrite %s's work?" % (
                        e, e.detail.get("published_by", "the other person")),
                    MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
                if ans == MSGBOX_YES:
                    self._say("Publishing anyway …")
                    return self._publish(trench, conn, True)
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
