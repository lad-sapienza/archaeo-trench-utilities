"""SectionBuilder — Generate section dialog for ArchaeoTrench Utilities."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel,
    QMessageBox, QVBoxLayout,
)

from .compat import BTN_OK, BTN_CANCEL, MSGBOX_YES, MSGBOX_NO, HORIZONTAL
from .dialog_sb_common import NO_SECTION_MESSAGE, SectionCombo

PROJECT_VAR_INTERVAL = "sb_sample_interval"


class SbGenerateDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("Section Builder — Generate section")
        self.setMinimumWidth(420)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self._section_combo = SectionCombo(self._iface)
        self._section_combo.currentIndexChanged.connect(self._load_interval)
        form.addRow("Section:", self._section_combo)

        self._interval_spin = QDoubleSpinBox()
        self._interval_spin.setDecimals(3)
        self._interval_spin.setRange(0.001, 100.0)
        self._interval_spin.setSingleStep(0.01)
        self._interval_spin.setSuffix(" m")
        self._interval_spin.setValue(0.05)
        self._load_interval()
        form.addRow("Sampling interval:", self._interval_spin)
        layout.addLayout(form)

        info = QLabel(
            "Samples all registered DEMs along the entire profile line and "
            "writes the resulting linestrings to sb_section_ln.\n\n"
            "• Annotations with exclude = 1 are jog segments: skipped entirely, "
            "they do not advance the section X axis.\n"
            "• All other stretches are sampled with every registered DEM. "
            "Annotations with a part label tag the output; unlabeled stretches "
            "produce segments with part = NULL.\n\n"
            "sb_section_ln is fully regenerated on every run."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        buttons = QDialogButtonBox(BTN_OK | BTN_CANCEL, HORIZONTAL, self)
        buttons.button(BTN_OK).setText("Generate")
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _load_interval(self, *_):
        """Show the sampling interval saved for the selected section."""
        from . import sections
        ref = self._section_combo.current_ref()
        saved = sections.get_setting(ref, PROJECT_VAR_INTERVAL) if ref else None
        if saved:
            try:
                self._interval_spin.setValue(float(saved))
            except (ValueError, TypeError):
                pass

    def _on_ok(self):
        from . import sb_project, sb_generate, sections

        ref = self._section_combo.current_ref()
        if ref is None:
            QMessageBox.warning(self, "No section", NO_SECTION_MESSAGE)
            return
        gpkg_path = ref.gpkg

        try:
            has_existing = sb_generate.has_existing_sections(gpkg_path)
        except RuntimeError as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return

        if has_existing:
            answer = QMessageBox.question(
                self, "Replace existing section?",
                "sb_section_ln already contains features.\n\n"
                "They will be replaced entirely. Continue?",
                MSGBOX_YES | MSGBOX_NO, MSGBOX_NO,
            )
            if answer != MSGBOX_YES:
                return

        try:
            stats = sb_generate.generate_section(
                gpkg_path, self._interval_spin.value(),
                sb_project.registered_dems(ref),
            )
        except RuntimeError as exc:
            QMessageBox.critical(self, "Generation failed", str(exc))
            return

        sections.set_setting(ref, PROJECT_VAR_INTERVAL, str(self._interval_spin.value()))

        lines = [
            f"  • {part or '(unclassified)'}"
            + (f"  [{dem}]" if dem else "")
            + f": {n} points"
            for dem, part, n in stats["segments"]
        ]

        notes = []
        if stats["skipped"]:
            notes.append(
                f"{stats['skipped']} annotation(s) skipped "
                "(excluded, unclassified, or missing DEM)."
            )
        if stats["errors"]:
            notes.append("Warnings:")
            notes.extend(f"  ⚠ {e}" for e in stats["errors"])

        QMessageBox.information(
            self, "Section generated",
            f"{len(stats['segments'])} segment(s) written to sb_section_ln"
            + (f" from {stats['total_annotations']} annotation(s):\n\n"
               + "\n".join(lines)
               if lines else ".")
            + ("\n\n" + "\n".join(notes) if notes else "")
        )
        self.accept()
