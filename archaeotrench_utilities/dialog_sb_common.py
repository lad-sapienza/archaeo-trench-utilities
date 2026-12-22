"""Section picker shared by the Section Builder dialogs.

A project can hold several sections (one GeoPackage each); every Section
Builder action works on one of them. The picker lists the sections found in
the project and preselects the one of the active layer.
"""

from __future__ import annotations

from qgis.PyQt.QtWidgets import QComboBox

NO_SECTION_TEXT = "— no section in this project —"


class SectionCombo(QComboBox):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        from qgis.core import QgsProject
        from . import sections

        self._refs = sections.list_sections(QgsProject.instance())
        if not self._refs:
            self.addItem(NO_SECTION_TEXT)
            self.setEnabled(False)
            return
        for ref in self._refs:
            self.addItem(ref.label)
        active = None
        try:
            active = sections.ref_for_layer(self._refs, iface.activeLayer())
        except Exception:
            pass
        if active is not None:
            self.setCurrentIndex(self._refs.index(active))

    def current_ref(self):
        """The selected SectionRef, or None when the project has no section."""
        idx = self.currentIndex()
        return self._refs[idx] if self._refs and 0 <= idx < len(self._refs) else None


NO_SECTION_MESSAGE = (
    "No section is initialised in this project.\n"
    "Run 'Section Builder → New section…' first."
)
