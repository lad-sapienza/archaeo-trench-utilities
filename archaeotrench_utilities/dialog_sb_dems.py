"""SectionBuilder — Manage DEMs dialog for ArchaeoTrench Utilities."""

from __future__ import annotations

import json

from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QVBoxLayout,
)

from .compat import (
    BTN_OK, BTN_CANCEL, HORIZONTAL,
    ITEM_USER_CHECKABLE, ITEM_ENABLED, CHECKED, UNCHECKED,
)
from .dialog_sb_common import NO_SECTION_MESSAGE, SectionCombo
from .sb_project import PROJECT_VAR_REGISTERED_DEMS


class SbDemsDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("Section Builder — Manage DEMs")
        self.setMinimumWidth(400)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        self._section_combo = SectionCombo(self._iface)
        self._section_combo.currentIndexChanged.connect(self._populate_list)
        form = QFormLayout()
        form.addRow("Section:", self._section_combo)
        layout.addLayout(form)

        layout.addWidget(QLabel(
            "Select the raster layers to use as DEMs in this section.\n"
            "The checked layers will appear in the dem_layer dropdown when "
            "editing sb_annotations."
        ))

        self._dem_list = QListWidget()
        layout.addWidget(self._dem_list)
        self._populate_list()

        info = QLabel(
            "The selection belongs to the chosen section: it is saved in the "
            "section's GeoPackage and applied immediately to its Annotations layer."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        buttons = QDialogButtonBox(BTN_OK | BTN_CANCEL, HORIZONTAL, self)
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _populate_list(self, *_):
        from qgis.core import QgsProject, QgsRasterLayer
        from . import sb_project

        self._dem_list.clear()
        ref = self._section_combo.current_ref()
        saved_names = set(sb_project.registered_dems(ref)) if ref else set()

        for layer in QgsProject.instance().mapLayers().values():
            if not isinstance(layer, QgsRasterLayer):
                continue
            item = QListWidgetItem(layer.name())
            item.setFlags(ITEM_USER_CHECKABLE | ITEM_ENABLED)
            item.setCheckState(CHECKED if layer.name() in saved_names else UNCHECKED)
            self._dem_list.addItem(item)

        if self._dem_list.count() == 0:
            self._dem_list.addItem(QListWidgetItem("— no raster layers in the project —"))

    def _checked_names(self) -> list:
        return [
            self._dem_list.item(i).text()
            for i in range(self._dem_list.count())
            if self._dem_list.item(i).checkState() == CHECKED
        ]

    def _on_ok(self):
        from . import sb_project, sections

        ref = self._section_combo.current_ref()
        if ref is None:
            QMessageBox.warning(self, "No section", NO_SECTION_MESSAGE)
            return

        checked = self._checked_names()
        sections.set_setting(ref, PROJECT_VAR_REGISTERED_DEMS, json.dumps(checked))
        # Update the ValueMap widget on sb_annotations if available
        sb_project.configure_annotations_widget(ref.gpkg, checked)

        if checked:
            QMessageBox.information(
                self, "DEMs registered",
                f"{len(checked)} DEM(s) registered:\n"
                + "\n".join(f"  • {n}" for n in checked)
                + "\n\nThe dem_layer dropdown on Annotations is now updated.",
            )
        else:
            QMessageBox.information(
                self, "DEMs cleared",
                "No DEMs registered. The dem_layer dropdown will be empty."
            )
        self.accept()
