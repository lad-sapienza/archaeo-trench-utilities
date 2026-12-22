"""Download trench from the central repository (PROTOTYPE dialog)."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from .compat import BTN_CLOSE, BTN_ROLE_ACCEPT, HORIZONTAL, MSGBOX_NO, MSGBOX_YES
from . import central
from . import central_section
from .central_widgets import ConnectionBar, TargetPicker


class CentralDownloadDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("ArchaeoTrench — Download from central repository")
        self.setMinimumWidth(560)
        self._picker = TargetPicker(iface, self)
        self._gpkg = self._picker.gpkg()
        self._build_ui()
        self._refresh_state()

    @staticmethod
    def _find_gpkg() -> str | None:
        from qgis.core import QgsProject
        from .context import _find_gpkg_path
        return _find_gpkg_path(QgsProject.instance())

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._picker.changed.connect(self._on_target)
        form.addRow("Download:", self._picker)
        self._gpkg_label = QLabel(self._gpkg or "No trench GeoPackage in the current project")
        self._gpkg_label.setWordWrap(True)
        form.addRow("GeoPackage:", self._gpkg_label)

        self._trench = QLineEdit()
        self._trench.setPlaceholderText("trench code as registered centrally, e.g. T23")
        form.addRow("Trench:", self._trench)
        self._fill_trench()

        layout.addLayout(form)
        self._bar = ConnectionBar(self._iface, self)
        self._bar.changed.connect(self._update_enabled)
        layout.addWidget(self._bar)

        warn = QLabel("The local features are replaced by the central copy of the trench "
                      "(or of the selected section). A backup of the GeoPackage is made first.")
        warn.setWordWrap(True)
        layout.addWidget(warn)

        self._state = QLabel("")
        self._state.setWordWrap(True)
        layout.addWidget(self._state)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMinimumHeight(140)
        layout.addWidget(self._log)

        buttons = QDialogButtonBox(BTN_CLOSE, HORIZONTAL, self)
        self._btn = buttons.addButton("Download", BTN_ROLE_ACCEPT)
        self._btn.clicked.connect(self._on_download)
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
        self._gpkg_label.setText(self._gpkg or "No trench GeoPackage in the current project")
        self._fill_trench()
        self._log.clear()
        self._refresh_state()
        self._update_enabled()

    def _update_enabled(self):
        if hasattr(self, "_btn"):
            self._btn.setEnabled(bool(self._gpkg and self._bar.connection()))

    def _refresh_state(self):
        if not self._gpkg:
            return
        try:
            st = (central_section.local_state(self._gpkg) if self._picker.is_section()
                  else central.local_state(self._gpkg))
        except Exception as e:
            self._state.setText("Cannot read the GeoPackage: %s" % e)
            return
        self._state.setText("%d features · based on central revision %d · %s" % (
            st["n_features"], st["base_revision"],
            "local changes not published" if st["dirty"] else "no local changes"))

    def _say(self, text):
        self._log.appendPlainText(text)
        QApplication.processEvents()

    def _open_edits(self) -> list[str]:
        from qgis.core import QgsProject, QgsVectorLayer
        return [lyr.name() for lyr in QgsProject.instance().mapLayers().values()
                if isinstance(lyr, QgsVectorLayer) and lyr.source().split("|")[0] == self._gpkg
                and lyr.isEditable()]

    def _on_download(self):
        trench = self._trench.text().strip()
        conn = self._bar.connection()
        if not conn:
            QMessageBox.warning(self, "Connection", "Choose the PostgreSQL connection in Settings → Central repository.")
            return
        if not trench:
            QMessageBox.warning(self, "Input required", "Please enter the trench code.")
            return
        edits = self._open_edits()
        if edits:
            QMessageBox.warning(self, "Layers in edit mode",
                                "Toggle editing off (saving) first on: %s" % ", ".join(edits))
            return
        self._log.clear()
        self._say("Downloading %s …" % trench)
        self._btn.setEnabled(False)
        try:
            self._download(trench, conn, force=False)
        finally:
            self._btn.setEnabled(True)
            self._refresh_state()

    def _download(self, trench, conn, force, new_server=False):
        try:
            if self._picker.is_section():
                res = central_section.download_section(self._gpkg, conn, force=force,
                                                       accept_new_server=new_server)
            else:
                res = central.download_trench(self._gpkg, trench, conn, force=force,
                                              accept_new_server=new_server)
        except central.CentralError as e:
            if e.code == "ATU_OTHER_SERVER" and not new_server:
                ans = QMessageBox.question(
                    self, "Different server?", "%s\n\nDownload from the new server?" % e,
                    MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
                if ans == MSGBOX_YES:
                    return self._download(trench, conn, force, True)
                self._say("Cancelled: %s" % e)
                return
            if e.code == "ATU_LOCAL_DIRTY" and not force:
                ans = QMessageBox.question(
                    self, "Download anyway?",
                    "%s\n\nDownload anyway? Your unpublished changes are replaced "
                    "(they stay in the backup)." % e, MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
                if ans == MSGBOX_YES:
                    self._say("Downloading anyway …")
                    return self._download(trench, conn, True, new_server)
                self._say("Cancelled: %s" % e)
                return
            self._say("Not downloaded: %s" % e)
            return
        self._reload_layers()
        self._say(central.summarize_download(res))
        if res.get("changed"):
            self._say("Published by %s on %s." % (res.get("published_by"), res.get("published_at")))
            if not res.get("fingerprint_matches"):
                self._say("Note: the local fingerprint differs from the one recorded by the "
                          "server (different rounding or a forced publish); the copy is still valid.")

    def _reload_layers(self):
        from qgis.core import QgsProject, QgsVectorLayer
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.source().split("|")[0] == self._gpkg:
                lyr.dataProvider().reloadData()
                lyr.triggerRepaint()
