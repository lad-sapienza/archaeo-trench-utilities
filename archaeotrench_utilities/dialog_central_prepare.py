"""Prepare the current trench GeoPackage for the central repository (PROTOTYPE)."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QVBoxLayout,
)

from .compat import BTN_CLOSE, BTN_ROLE_ACTION, BTN_ROLE_ACCEPT, HORIZONTAL
from . import central_migrate as cm


class CentralPrepareDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.setWindowTitle("ArchaeoTrench — Prepare trench for the central repository")
        self.setMinimumWidth(560)
        from qgis.core import QgsProject
        from .context import _find_gpkg_path
        self._gpkg = _find_gpkg_path(QgsProject.instance())

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Adds the uuid and trench columns, gives every feature a unique uuid and sets the "
            "trench code on all layers. A backup copy of the GeoPackage is made first. "
            "Safe to run more than once.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        lbl = QLabel(self._gpkg or "No trench GeoPackage in the current project")
        lbl.setWordWrap(True)
        form.addRow("GeoPackage:", lbl)
        self._trench = QLineEdit(cm.suggest_trench(self._gpkg) if self._gpkg else "")
        self._trench.setPlaceholderText("trench code as registered centrally, e.g. T23")
        form.addRow("Trench code:", self._trench)
        layout.addLayout(form)
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMinimumHeight(150)
        layout.addWidget(self._log)

        buttons = QDialogButtonBox(BTN_CLOSE, HORIZONTAL, self)
        self._btn_plan = buttons.addButton("Preview", BTN_ROLE_ACTION)
        self._btn_run = buttons.addButton("Prepare", BTN_ROLE_ACCEPT)
        self._btn_plan.clicked.connect(self._on_preview)
        self._btn_run.clicked.connect(self._on_run)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for b in (self._btn_plan, self._btn_run):
            b.setEnabled(bool(self._gpkg))

    def _unsaved(self) -> list[str]:
        from qgis.core import QgsProject, QgsVectorLayer
        return [l.name() for l in QgsProject.instance().mapLayers().values()
                if isinstance(l, QgsVectorLayer) and l.source().split("|")[0] == self._gpkg
                and l.isEditable()]

    def _describe(self, p) -> str:
        if p["nothing_to_do"]:
            return "Nothing to do: already prepared."
        lines = []
        if p["missing_columns"]:
            lines.append("Columns to add: %s" % ", ".join(p["missing_columns"]))
        lines.append("Features without uuid: %d" % p["missing_uuid"])
        if p["duplicate_uuid"]:
            lines.append("Duplicated uuids to renew: %d" % p["duplicate_uuid"])
        lines.append("Rows whose trench will be set: %d" % p["trench_to_set"])
        if p["other_trench_values"]:
            lines.append("Existing trench values that will be replaced: %s"
                         % ", ".join("'%s'" % v for v in p["other_trench_values"]))
        return "\n".join(lines)

    def _on_preview(self):
        self._log.clear()
        try:
            self._log.appendPlainText(self._describe(cm.plan(self._gpkg, self._trench.text().strip())))
        except Exception as e:
            self._log.appendPlainText("Cannot read the GeoPackage: %s" % e)

    def _on_run(self):
        trench = self._trench.text().strip()
        if not trench:
            QMessageBox.warning(self, "Input required", "Please enter the trench code.")
            return
        open_edits = self._unsaved()
        if open_edits:
            QMessageBox.warning(self, "Layers in edit mode",
                                "Toggle editing off (saving) first on: %s" % ", ".join(open_edits))
            return
        self._log.clear()
        try:
            res = cm.prepare(self._gpkg, trench)
        except cm.MigrationError as e:
            self._log.appendPlainText("Not done: %s" % e)
            return
        self._after(trench, res)

    def _after(self, trench, res):
        from qgis.core import QgsExpressionContextUtils, QgsProject, QgsVectorLayer
        project = QgsProject.instance()
        QgsExpressionContextUtils.setProjectVariable(project, "at_trench", trench)
        for lyr in project.mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.source().split("|")[0] == self._gpkg:
                lyr.dataProvider().reloadData()
                lyr.updateFields()
                lyr.triggerRepaint()
        self._log.appendPlainText(self._describe(res) if not res["nothing_to_do"] else "Already prepared.")
        if res.get("backup"):
            self._log.appendPlainText("\nDone. Backup: %s" % res["backup"])
        self._log.appendPlainText(
            "\nNext: save the project, then run Sync from template to load the new forms "
            "(uuid and trench are filled automatically for new features).")
