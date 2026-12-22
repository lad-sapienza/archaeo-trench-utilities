"""SectionBuilder — Create offset polygon dialog for ArchaeoTrench Utilities."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel,
    QMessageBox, QVBoxLayout,
)

from .compat import BTN_OK, BTN_CANCEL, HORIZONTAL
from .dialog_sb_common import NO_SECTION_MESSAGE, SectionCombo

PROJECT_VAR_OFFSET = "sb_offset_poly_offset"


class SbOffsetPolyDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("Section Builder — Create offset polygon")
        self.setMinimumWidth(400)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self._section_combo = SectionCombo(self._iface)
        form.addRow("Section:", self._section_combo)

        self._sel_label = QLabel()
        form.addRow("Selection:", self._sel_label)

        self._offset_spin = QDoubleSpinBox()
        self._offset_spin.setDecimals(3)
        self._offset_spin.setRange(0.001, 100.0)
        self._offset_spin.setSingleStep(0.1)
        self._offset_spin.setSuffix(" m")
        self._offset_spin.setValue(0.5)
        self._section_combo.currentIndexChanged.connect(self._on_section_changed)
        self._on_section_changed()
        form.addRow("Downward offset:", self._offset_spin)
        layout.addLayout(form)

        info = QLabel(
            "For each selected segment in sb_section_ln, builds a closed polygon "
            "in sb_section_plg using the segment as the top edge and a copy "
            "shifted downward by the offset as the base.\n\n"
            "The part field is copied from the source segment. "
            "Polygons are appended — existing features are not removed."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        buttons = QDialogButtonBox(BTN_OK | BTN_CANCEL, HORIZONTAL, self)
        buttons.button(BTN_OK).setText("Create polygon(s)")
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_section_changed(self, *_):
        """Refresh the selection count and the saved offset of the selected section."""
        from . import sections
        from .sb_generate import _open_table

        ref = self._section_combo.current_ref()
        n_selected = 0
        if ref is not None:
            try:
                n_selected = _open_table(ref.gpkg, "sb_section_ln").selectedFeatureCount()
            except RuntimeError:
                pass
            saved = sections.get_setting(ref, PROJECT_VAR_OFFSET)
            if saved:
                try:
                    self._offset_spin.setValue(float(saved))
                except (ValueError, TypeError):
                    pass
        self._sel_label.setText(f"{n_selected} segment(s) selected in sb_section_ln")

    def _on_ok(self):
        from . import sb_offset_poly, sections

        ref = self._section_combo.current_ref()
        if ref is None:
            QMessageBox.warning(self, "No section", NO_SECTION_MESSAGE)
            return
        gpkg_path = ref.gpkg

        try:
            stats = sb_offset_poly.create_offset_polygons(
                gpkg_path, self._offset_spin.value()
            )
        except RuntimeError as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return

        sections.set_setting(ref, PROJECT_VAR_OFFSET, str(self._offset_spin.value()))

        msg = f"{stats['n_written']} polygon(s) written to sb_section_plg."
        if stats["n_skipped"]:
            msg += f"\n{stats['n_skipped']} segment(s) skipped (empty geometry)."
        QMessageBox.information(self, "Done", msg)
        self.accept()
