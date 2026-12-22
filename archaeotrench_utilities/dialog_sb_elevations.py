"""SectionBuilder — Populate elevation labels dialog for ArchaeoTrench Utilities."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLabel, QMessageBox, QVBoxLayout,
)

from .compat import BTN_OK, BTN_CANCEL, HORIZONTAL
from .dialog_sb_common import NO_SECTION_MESSAGE, SectionCombo


class SbElevationsDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("Section Builder — Populate elevation labels")
        self.setMinimumWidth(420)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self._section_combo = SectionCombo(self._iface)
        form.addRow("Section:", self._section_combo)
        layout.addLayout(form)

        info = QLabel(
            "Fills the 'elev' field of sb_section_elevations from the nearest "
            "point on sb_section_ln (closest-segment search in 2D section space).\n\n"
            "With multiple overlapping strata, a label placed near a specific "
            "profile picks up that profile's elevation.\n\n"
            "Only empty 'elev' values are filled — existing values are kept "
            "as manual overrides. Values are rounded to 2 decimals."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        buttons = QDialogButtonBox(BTN_OK | BTN_CANCEL, HORIZONTAL, self)
        buttons.button(BTN_OK).setText("Populate")
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_ok(self):
        from . import sb_elevations

        ref = self._section_combo.current_ref()
        if ref is None:
            QMessageBox.warning(self, "No section", NO_SECTION_MESSAGE)
            return
        gpkg_path = ref.gpkg

        try:
            stats = sb_elevations.populate_labels(gpkg_path)
        except RuntimeError as exc:
            QMessageBox.critical(self, "Population failed", str(exc))
            return

        msg = f"{stats['populated']} label(s) populated."
        if stats["skipped"]:
            msg += f"\n{stats['skipped']} label(s) already had a value — kept."
        QMessageBox.information(self, "Labels populated", msg)
        self.accept()
