"""Context browser dock for ArchaeoTrench Utilities.

A side panel listing every context in the trench GeoPackage. Ticking a
context shows it; the panel rewrites the provider filter of the browser
layers (see context_browser.py). Layer switches toggle elevations, detail,
contexts and elevation changes, and named sets (e.g. a phase) can be saved
in the GeoPackage and reloaded with one click.
"""

from __future__ import annotations

from qgis.gui import QgsDockWidget
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QToolButton, QVBoxLayout, QWidget,
)

from . import context_browser as cb
from .compat import CHECKED, ITEM_USER_CHECKABLE, MSGBOX_NO, MSGBOX_YES, UNCHECKED, USER_ROLE

_APPLY_DELAY_MS = 150


class ContextBrowserDock(QgsDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__("Context browser", parent)
        self.setObjectName("ArchaeoTrenchContextBrowserDock")
        self._iface = iface
        self._gpkg: str | None = None
        self._loading = False
        self._layer_boxes: dict = {}

        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(_APPLY_DELAY_MS)
        self._apply_timer.timeout.connect(self._apply)

        self._build_ui()

        from qgis.core import QgsProject
        project = QgsProject.instance()
        project.readProject.connect(self._on_project_changed)
        project.cleared.connect(self._on_project_changed)
        self.reload()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        body = QWidget(self)
        layout = QVBoxLayout(body)

        # Saved sets
        sets_row = QHBoxLayout()
        sets_row.addWidget(QLabel("Set:"))
        self._set_combo = QComboBox()
        self._set_combo.setToolTip("Saved selections (e.g. the contexts of a phase)")
        self._set_combo.activated.connect(self._on_set_activated)
        sets_row.addWidget(self._set_combo, 1)
        self._btn_save_set = self._tool_button("Save…", "Save the ticked contexts as a set", self._save_set)
        self._btn_del_set = self._tool_button("Delete", "Delete the selected set", self._delete_set)
        sets_row.addWidget(self._btn_save_set)
        sets_row.addWidget(self._btn_del_set)
        layout.addLayout(sets_row)

        # Search
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search contexts…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_search)
        layout.addWidget(self._search)

        # List
        self._list = QListWidget()
        self._list.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self._list, 1)

        # Bulk actions
        bulk = QHBoxLayout()
        bulk.addWidget(self._tool_button("All", "Tick all listed contexts (honours the search)", lambda: self._bulk("all")))
        bulk.addWidget(self._tool_button("None", "Untick all listed contexts (honours the search)", lambda: self._bulk("none")))
        bulk.addWidget(self._tool_button("Invert", "Invert the ticks of the listed contexts", lambda: self._bulk("invert")))
        bulk.addStretch(1)
        bulk.addWidget(self._tool_button("From map", "Tick the contexts of the features selected on the map", self._from_map))
        bulk.addWidget(self._tool_button("Zoom", "Zoom to the contexts shown", self._zoom))
        layout.addLayout(bulk)

        # Layer switches
        self._layers_box = QGroupBox("Show")
        self._layers_layout = QVBoxLayout(self._layers_box)
        layout.addWidget(self._layers_box)

        # Status
        status_row = QHBoxLayout()
        self._status = QLabel()
        self._status.setWordWrap(True)
        status_row.addWidget(self._status, 1)
        status_row.addWidget(self._tool_button("Reload", "Re-read contexts and sets from the GeoPackage", self.reload))
        layout.addLayout(status_row)

        self.setWidget(body)

    def _tool_button(self, text, tooltip, slot):
        btn = QToolButton()
        btn.setText(text)
        btn.setToolTip(tooltip)
        btn.clicked.connect(slot)
        return btn

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    def _on_project_changed(self, *args):
        cb.forget_session_layers()
        # Deferred: layers of a project being read are not all registered yet.
        QTimer.singleShot(0, self.reload)

    def reload(self):
        from qgis.core import QgsProject
        project = QgsProject.instance()
        self._apply_timer.stop()
        self._gpkg = cb.find_gpkg_path(project)
        enabled = self._gpkg is not None
        for w in (self._set_combo, self._btn_save_set, self._btn_del_set,
                  self._search, self._list, self._layers_box):
            w.setEnabled(enabled)

        self._loading = True
        try:
            self._list.clear()
            if not enabled:
                self._status.setText("No trench GeoPackage in the current project.")
                self._rebuild_layer_switches([])
                self._reload_sets()
                return

            try:
                infos = cb.list_contexts(self._gpkg)
            except Exception as exc:
                self._status.setText(f"Could not read the GeoPackage: {exc}")
                return

            # Layers that are already there keep their filter; the selection is
            # read back from the project variable (or, failing that, nothing).
            had_layers = bool(cb.browser_layers(project))
            selected = set(cb.stored_selection(project)) if had_layers else set()

            for info in infos:
                item = QListWidgetItem(info.label)
                item.setData(USER_ROLE, info.context)
                item.setToolTip(info.tooltip)
                item.setFlags(item.flags() | ITEM_USER_CHECKABLE)
                item.setCheckState(CHECKED if info.context in selected else UNCHECKED)
                self._list.addItem(item)

            self._rebuild_layer_switches(cb.present_tables(self._gpkg))
            self._reload_sets()
            self._apply_search(self._search.text())
        finally:
            self._loading = False
        self._update_status()

    def _reload_sets(self, select: str | None = None):
        current = select or self._set_combo.currentData()
        self._set_combo.clear()
        self._set_combo.addItem("—", None)
        if self._gpkg:
            try:
                for name in cb.list_sets(self._gpkg):
                    self._set_combo.addItem(name, name)
            except Exception:
                pass
        idx = self._set_combo.findData(current) if current else 0
        self._set_combo.setCurrentIndex(max(idx, 0))
        self._btn_del_set.setEnabled(bool(self._gpkg) and self._set_combo.currentData() is not None)

    def _rebuild_layer_switches(self, tables):
        from qgis.core import QgsProject
        while self._layers_layout.count():
            w = self._layers_layout.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._layer_boxes.clear()
        labels = dict(cb.BROWSER_TABLES)
        project = QgsProject.instance()
        for table in tables:
            box = QCheckBox(labels.get(table, table))
            visible = cb.table_visible(project, table)
            box.setChecked(True if visible is None else visible)
            box.toggled.connect(lambda on, t=table: self._on_layer_toggled(t, on))
            self._layers_layout.addWidget(box)
            self._layer_boxes[table] = box

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------

    def _checked_contexts(self) -> list:
        return [
            self._list.item(i).data(USER_ROLE)
            for i in range(self._list.count())
            if self._list.item(i).checkState() == CHECKED
        ]

    def _set_checked(self, contexts):
        wanted = {str(c) for c in contexts}
        self._loading = True
        try:
            for i in range(self._list.count()):
                item = self._list.item(i)
                item.setCheckState(CHECKED if item.data(USER_ROLE) in wanted else UNCHECKED)
        finally:
            self._loading = False
        self._schedule_apply()

    def _on_item_changed(self, _item):
        if not self._loading:
            self._schedule_apply()

    def _bulk(self, mode):
        self._loading = True
        try:
            for i in range(self._list.count()):
                item = self._list.item(i)
                if item.isHidden():
                    continue
                if mode == "all":
                    item.setCheckState(CHECKED)
                elif mode == "none":
                    item.setCheckState(UNCHECKED)
                else:
                    item.setCheckState(UNCHECKED if item.checkState() == CHECKED else CHECKED)
        finally:
            self._loading = False
        self._schedule_apply()

    def _apply_search(self, text):
        needle = (text or "").strip().lower()
        for i in range(self._list.count()):
            item = self._list.item(i)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def _schedule_apply(self):
        # A manual change detaches the ticks from the set shown in the combo.
        if self._set_combo.currentData() and \
                set(self._checked_contexts()) != set(self._current_set_contexts()):
            self._set_combo.setCurrentIndex(0)
            self._btn_del_set.setEnabled(False)
        self._apply_timer.start()
        self._update_status()

    def _current_set_contexts(self) -> list:
        name = self._set_combo.currentData()
        if not name or not self._gpkg:
            return []
        try:
            return cb.read_set(self._gpkg, name)
        except Exception:
            return []

    def _apply(self):
        from qgis.core import QgsProject
        if not self._gpkg:
            return
        project = QgsProject.instance()
        if not cb.browser_layers(project):
            cb.ensure_browser_layers(project, self._gpkg)
            for table, box in self._layer_boxes.items():
                cb.set_table_visible(project, table, box.isChecked())
        skipped = cb.apply_selection(project, self._checked_contexts())
        if skipped:
            self._iface.messageBar().pushWarning(
                "ArchaeoTrench",
                "Not filtered (layer in editing mode): " + ", ".join(skipped),
            )
        self._update_status()

    def _update_status(self):
        if not self._gpkg:
            return
        total = self._list.count()
        shown = len(self._checked_contexts())
        text = f"{shown} of {total} contexts shown"
        name = self._set_combo.currentData()
        if name:
            text += f" — set “{name}”"
        self._status.setText(text)

    # ------------------------------------------------------------------
    # Sets
    # ------------------------------------------------------------------

    def _on_set_activated(self, _index):
        name = self._set_combo.currentData()
        self._btn_del_set.setEnabled(name is not None)
        if not name:
            return
        contexts = self._current_set_contexts()
        known = {self._list.item(i).data(USER_ROLE) for i in range(self._list.count())}
        missing = [c for c in contexts if c not in known]
        self._set_checked(contexts)
        self._set_combo.setCurrentIndex(self._set_combo.findData(name))
        self._btn_del_set.setEnabled(True)
        self._update_status()
        if missing:
            self._iface.messageBar().pushInfo(
                "ArchaeoTrench",
                f"Set “{name}”: {len(missing)} context(s) not in this trench ({', '.join(missing[:10])}"
                + ("…" if len(missing) > 10 else "") + ")",
            )

    def _save_set(self):
        if not self._gpkg:
            return
        contexts = self._checked_contexts()
        if not contexts:
            QMessageBox.information(self, "Save set", "Tick at least one context first.")
            return
        default = self._set_combo.currentData() or ""
        name, ok = QInputDialog.getText(self, "Save set", "Set name (e.g. Phase III):", text=default)
        name = (name or "").strip()
        if not ok or not name:
            return
        if name in cb.list_sets(self._gpkg) and name != default:
            if QMessageBox.question(self, "Save set", f"Replace the existing set “{name}”?",
                                    MSGBOX_YES | MSGBOX_NO) != MSGBOX_YES:
                return
        try:
            cb.save_set(self._gpkg, name, contexts)
        except Exception as exc:
            QMessageBox.critical(self, "Save set", f"Could not save the set: {exc}")
            return
        self._reload_sets(select=name)
        self._update_status()

    def _delete_set(self):
        name = self._set_combo.currentData()
        if not name or not self._gpkg:
            return
        if QMessageBox.question(self, "Delete set", f"Delete the set “{name}”?\n"
                                "The contexts themselves are not touched.",
                                MSGBOX_YES | MSGBOX_NO) != MSGBOX_YES:
            return
        cb.delete_set(self._gpkg, name)
        self._reload_sets()
        self._update_status()

    # ------------------------------------------------------------------
    # Map
    # ------------------------------------------------------------------

    def _from_map(self):
        from qgis.core import QgsProject
        found = cb.contexts_from_map_selection(QgsProject.instance())
        if not found:
            self._iface.messageBar().pushInfo(
                "ArchaeoTrench", "No selected features with a context value."
            )
            return
        self._set_checked(set(self._checked_contexts()) | found)

    def _zoom(self):
        from qgis.core import QgsProject
        self._apply_timer.stop()
        self._apply()
        if not cb.zoom_to_selection(self._iface, QgsProject.instance()):
            self._iface.messageBar().pushInfo("ArchaeoTrench", "Nothing to zoom to.")

    def _on_layer_toggled(self, table, on):
        from qgis.core import QgsProject
        cb.set_table_visible(QgsProject.instance(), table, on)

    # ------------------------------------------------------------------
    # Teardown
    # ------------------------------------------------------------------

    def disconnect_project(self):
        from qgis.core import QgsProject
        project = QgsProject.instance()
        for signal in (project.readProject, project.cleared):
            try:
                signal.disconnect(self._on_project_changed)
            except (TypeError, RuntimeError):
                pass
