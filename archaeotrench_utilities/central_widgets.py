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
