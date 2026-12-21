"""SectionBuilder — New section dialog for ArchaeoTrench Utilities."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout,
    QLabel, QLineEdit, QMessageBox, QVBoxLayout,
)

from .compat import BTN_OK, BTN_CANCEL, MSGBOX_YES, MSGBOX_NO, HORIZONTAL
from .sb_project import PROJECT_VAR_SECTION_NAME


class SbProjectDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self.setWindowTitle("Section Builder — New section")
        self.setMinimumWidth(400)
        self._build_ui()

    def _build_ui(self):
        from qgis.core import QgsProject, QgsExpressionContextUtils
        from qgis.gui import QgsProjectionSelectionWidget
        from . import sections

        layout = QVBoxLayout(self)
        form = QFormLayout()

        # In a trench project the section becomes a GeoPackage of its own, linked to
        # the trench; elsewhere the Section Builder works as a standalone tool.
        self._trench = sections.trench_context(QgsProject.instance())

        self._name_edit = QLineEdit()
        if self._trench:
            form.addRow("Trench:", QLabel(self._trench["trench"]))
            self._name_edit.setPlaceholderText("e.g. E, N, A-A'")
            self._crs_widget = None
        else:
            self._name_edit.setPlaceholderText("e.g. F5-07")
            saved_name = QgsExpressionContextUtils.projectScope(
                QgsProject.instance()
            ).variable(PROJECT_VAR_SECTION_NAME)
            if saved_name:
                self._name_edit.setText(saved_name)
        form.addRow("Section name:", self._name_edit)

        if not self._trench:
            # Nominal CRS for the local section space — must be projected (metres)
            # so that the section view and measure tools work in metres.
            self._crs_widget = QgsProjectionSelectionWidget()
            project_crs = QgsProject.instance().crs()
            if project_crs.isValid() and not project_crs.isGeographic():
                self._crs_widget.setCrs(project_crs)
            form.addRow("Section CRS:", self._crs_widget)

        layout.addLayout(form)

        if self._trench:
            text = (
                "Adds a section to this trench. The section is a GeoPackage of its own "
                "({trench}-{section}.gpkg in the trench's sections/ folder) created from "
                "the section template, and its layers are added to the project in a "
                "'Section — {name}' group.\n\n"
                "The name is free text but identifies the section within the trench "
                "(and in the central repository): it must be unique ignoring case and "
                "cannot contain \\ / : * ? \" < > |.\n\n"
            )
        else:
            text = (
                "This project is not a trench project: creates sb_* tables in the project "
                "GeoPackage (vectors.gpkg if present, otherwise {name}.gpkg) and adds all "
                "section layers to the current project.\n\n"
                "Section CRS is nominal: section coordinates are local "
                "(x = distance along the line, y = elevation). Pick any projected CRS "
                "in metres — the project CRS is usually fine.\n\n"
            )
        info = QLabel(
            text
            + "Next steps:\n"
            "1. Draw sb_section_line in plan view.\n"
            "2. Register DEMs via Manage DEMs…\n"
            "3. Draw sb_annotations (snapped to the section line) to label stretches "
            "and mark jogs (exclude = 1).\n"
            "4. Run Generate section… to produce sb_section_ln."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        buttons = QDialogButtonBox(BTN_OK | BTN_CANCEL, HORIZONTAL, self)
        buttons.button(BTN_OK).setText("Add section" if self._trench else "Initialise")
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_ok(self):
        if self._trench:
            self._add_trench_section()
        else:
            self._init_standalone()

    def _add_trench_section(self):
        from . import sb_project as sb, sections

        try:
            name = sections.validate_section_name(self._name_edit.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid section name", str(exc))
            return

        # A section stored in the trench but not loaded in this project: offer to load it.
        existing = sections.section_gpkg_path(
            self._trench["dir"], self._trench["trench"], name)
        if existing.exists() and sections.section_info(existing):
            answer = QMessageBox.question(
                self, "Section already exists",
                f"The trench already has the section “{name}” but it is not in this "
                "project.\n\nAdd its layers to the project?",
                MSGBOX_YES | MSGBOX_NO, MSGBOX_YES,
            )
            if answer != MSGBOX_YES:
                return
            try:
                gpkg_path = sb.load_section(existing)
            except RuntimeError as exc:
                QMessageBox.critical(self, "Could not add the section", str(exc))
                return
        else:
            try:
                gpkg_path = sb.add_trench_section(self._trench, name)
            except (ValueError, FileExistsError, FileNotFoundError, RuntimeError) as exc:
                QMessageBox.critical(self, "Could not add the section", str(exc))
                return

        QMessageBox.information(
            self, "Section added",
            f"Section layers added to the project.\nGeoPackage: {gpkg_path}",
        )
        self.accept()

    def _init_standalone(self):
        section_name = self._name_edit.text().strip()

        if not section_name:
            QMessageBox.warning(self, "Input required", "Please enter a section name.")
            return

        section_crs = self._crs_widget.crs()
        if not section_crs.isValid() or section_crs.isGeographic():
            QMessageBox.warning(
                self, "Invalid CRS",
                "Please select a projected CRS (units in metres).\n"
                "A geographic CRS would render the section space in degrees."
            )
            return

        from . import sb_project as sb

        try:
            gpkg_path = sb.resolve_gpkg_path(section_name)
        except RuntimeError as exc:
            QMessageBox.critical(self, "Initialisation failed", str(exc))
            return

        existing = sb.existing_sb_tables(gpkg_path)
        if existing:
            answer = QMessageBox.question(
                self, "Replace existing section?",
                "The GeoPackage already contains section tables:\n\n"
                + "\n".join(f"  • {t}" for t in existing)
                + "\n\nThey will be DROPPED and recreated. All extracted "
                "profiles, classifications and drawn geometries in these "
                "tables will be lost. Continue?",
                MSGBOX_YES | MSGBOX_NO, MSGBOX_NO,
            )
            if answer != MSGBOX_YES:
                return

        try:
            gpkg_path = sb.init_section(section_name, section_crs)
        except RuntimeError as exc:
            QMessageBox.critical(self, "Initialisation failed", str(exc))
            return

        QMessageBox.information(
            self,
            "Section initialised",
            f"Section layers added to project.\nGeoPackage: {gpkg_path}",
        )
        self.accept()
