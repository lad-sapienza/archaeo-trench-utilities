"""Shared widget of the central-repository dialogs: which server is in use.

The connection is chosen once, in Settings → Central repository; the dialogs only
show it (read only) and offer a shortcut to Settings.
"""

from __future__ import annotations

from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from . import central


class ConnectionBar(QWidget):
    """'Server: <connection> (host:port/db)  [Settings…]' — read only."""

    changed = pyqtSignal()

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._label = QLabel()
        self._label.setWordWrap(True)
        lay.addWidget(self._label, 1)
        btn = QPushButton("Settings…")
        btn.setToolTip("Choose the PostgreSQL connection in Settings → Central repository")
        btn.clicked.connect(self._open_settings)
        lay.addWidget(btn)
        self.refresh()

    def connection(self) -> str | None:
        """The usable connection name, or None."""
        try:
            return central.require_connection()
        except central.CentralError:
            return None

    def refresh(self):
        name = self.connection()
        if name:
            try:
                ident = central.connection_identity(name)
            except central.CentralError:
                ident = "?"
            self._label.setText("Server: <b>%s</b> (%s)" % (name, ident))
        else:
            self._label.setText("<span style='color:#b00020'>No connection chosen — "
                                "set it in Settings → Central repository.</span>")
        self.changed.emit()

    def _open_settings(self):
        from .compat import exec_dialog
        from .dialog_settings import SettingsDialog
        exec_dialog(SettingsDialog(self._iface, self))
        self.refresh()


class TargetPicker(QWidget):
    """Which unit of the project the dialog works on: the trench plan or one of its sections.

    Each section is its own GeoPackage and its own unit in the central repository, so
    publish / download / lock act on exactly one of them at a time.
    """

    changed = pyqtSignal()
    PLAN_TEXT = "Trench plan"

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        from qgis.core import QgsProject
        from . import sections
        from .context import _find_gpkg_path

        self._items = []        # (gpkg, section name | None)
        plan = _find_gpkg_path(QgsProject.instance())
        if plan and sections.section_info(plan) is None:
            self._items.append((plan, None))
        refs = [r for r in sections.list_sections(QgsProject.instance()) if not r.legacy]
        self._items.extend((str(r.gpkg), r.name) for r in refs)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        from qgis.PyQt.QtWidgets import QComboBox
        self._combo = QComboBox()
        for gpkg, name in self._items:
            self._combo.addItem(self.PLAN_TEXT if name is None else "Section %s" % name)
        if not self._items:
            self._combo.addItem("— nothing to synchronise in this project —")
            self._combo.setEnabled(False)
        lay.addWidget(self._combo, 1)
        try:
            active = sections.ref_for_layer(refs, iface.activeLayer())
        except Exception:
            active = None
        if active is not None:
            for i, (_g, name) in enumerate(self._items):
                if name == active.name and _g == str(active.gpkg):
                    self._combo.setCurrentIndex(i)
        self._combo.currentIndexChanged.connect(lambda _i: self.changed.emit())

    def _current(self):
        i = self._combo.currentIndex()
        return self._items[i] if self._items and 0 <= i < len(self._items) else (None, None)

    def gpkg(self) -> str | None:
        return self._current()[0]

    def section(self) -> str | None:
        """The section name, or None when the trench plan is selected."""
        return self._current()[1]

    def is_section(self) -> bool:
        return self._current()[1] is not None

    def trench(self) -> str | None:
        """Parent trench of the selected section (None for the plan or when unreadable)."""
        gpkg, name = self._current()
        if gpkg is None or name is None:
            return None
        from . import sections
        info = sections.section_info(gpkg)
        return info[0] if info else None
