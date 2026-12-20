"""Context browser dock and set-group watcher for ArchaeoTrench Utilities.

ContextSetWatcher lives as long as the plugin, dock open or not. It puts a
clickable indicator next to every set group in the Layers panel, keeps the
saved set in step when a group is renamed there, and tells the dock when
set groups appear, disappear or are selected.

ContextBrowserDock has two parts: "Sets on map" (add, create, rename,
remove, save and revert set groups) and the list of contexts, whose ticks
edit the active set. Changes are shown on the map at once and marked with
"*" until saved.
"""

from __future__ import annotations

from qgis.gui import QgsDockWidget, QgsLayerTreeViewIndicator
from qgis.PyQt.QtCore import QObject, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QToolButton,
    QVBoxLayout, QWidget,
)

from . import context_browser as cb
from .compat import (
    CHECKED, ITEM_USER_CHECKABLE, MSGBOX_NO, MSGBOX_YES, TOOLBTN_INSTANT_POPUP,
    UNCHECKED, USER_ROLE,
)
from .icons import themed_icon

_APPLY_DELAY_MS = 150
_INDICATOR_PROPERTY = "archaeotrench_cb_indicator"


# ---------------------------------------------------------------------------
# Watcher
# ---------------------------------------------------------------------------

class ContextSetWatcher(QObject):
    """Indicators, rename sync and change notifications for set groups."""

    setsChanged = pyqtSignal()          # groups added, removed, renamed, project changed
    setSelected = pyqtSignal(str)       # a set group became current in the Layers panel
    openRequested = pyqtSignal(str)     # the indicator of a set group was clicked
    projectChanged = pyqtSignal()       # a project was read or cleared

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self._icon = themed_icon("stack-2")
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(0)
        self._refresh_timer.timeout.connect(self._refresh)

        from qgis.core import QgsProject
        project = QgsProject.instance()
        root = project.layerTreeRoot()
        self._connections = [
            (project.readProject, self._on_project_read),
            (project.cleared, self._on_project_cleared),
            (root.addedChildren, self._schedule_refresh),
            (root.removedChildren, self._schedule_refresh),
            (root.nameChanged, self._on_name_changed),
        ]
        for signal, slot in self._connections:
            signal.connect(slot)

        view = self._view()
        if view is not None:
            # clicked: also when the group already was the current item.
            view.clicked.connect(self._on_current_changed)
            self._connections.append((view.clicked, self._on_current_changed))
            if view.selectionModel() is not None:
                view.selectionModel().currentChanged.connect(self._on_current_changed)
                self._connections.append((view.selectionModel().currentChanged, self._on_current_changed))

        cb.migrate_legacy(project)
        self._refresh()

    def _view(self):
        try:
            return self._iface.layerTreeView()
        except AttributeError:
            return None

    def disconnect_all(self):
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._connections = []
        view = self._view()
        if view is None:
            return
        from qgis.core import QgsProject
        for group in cb.set_groups(QgsProject.instance()):
            for ind in list(view.indicators(group)):
                if ind.property(_INDICATOR_PROPERTY):
                    view.removeIndicator(group, ind)

    # -- signals -------------------------------------------------------------

    def _on_project_read(self, *_args):
        from qgis.core import QgsProject
        cb.forget_session_layers()
        cb.migrate_legacy(QgsProject.instance())
        # Deferred: layers of a project being read are not all registered yet.
        QTimer.singleShot(0, self.projectChanged.emit)
        self._schedule_refresh()

    def _on_project_cleared(self, *_args):
        cb.forget_session_layers()
        QTimer.singleShot(0, self.projectChanged.emit)
        self._schedule_refresh()

    def _schedule_refresh(self, *_args):
        self._refresh_timer.start()

    def _on_current_changed(self, index, *_args):
        """Current item changed or item clicked in the Layers panel."""
        view = self._view()
        if view is None or not index.isValid():
            return
        group = cb.set_group_of(view.index2node(index))
        if group is not None:
            self.setSelected.emit(cb.group_set_name(group))

    def _on_name_changed(self, node, text):
        """A set group renamed in the Layers panel: rename the set too."""
        if not cb.is_set_group(node):
            return
        old = cb.group_set_name(node)
        new = cb.parse_display_name(text)
        if new == old:
            # Same set name: just restore the " *" marker if it was edited away.
            wanted = cb.display_name(old, cb.group_dirty(node))
            if node.name() != wanted:
                QTimer.singleShot(0, lambda: node.setName(wanted))
            return
        error = self.rename_set(node, new)
        if error:
            QTimer.singleShot(0, lambda: node.setName(cb.display_name(old, cb.group_dirty(node))))
            self._iface.messageBar().pushWarning("ArchaeoTrench", error)

    # -- operations shared with the dock -------------------------------------

    def rename_set(self, group, new: str) -> str | None:
        """Rename a set group and, if saved, the set itself. Returns an error."""
        from qgis.core import QgsProject
        project = QgsProject.instance()
        old = cb.group_set_name(group)
        new = (new or "").strip()
        if not new:
            return "A set needs a name."
        if new == old:
            return None
        other = cb.find_group(project, new)
        if other is not None and other is not group:
            return f"A set named “{new}” is already on the map."
        gpkg = cb.find_gpkg_path(project)
        if gpkg:
            saved = cb.list_sets(gpkg)
            if new in saved:
                return f"A saved set named “{new}” already exists."
            if old in saved:
                try:
                    cb.rename_set(gpkg, old, new)
                except Exception as exc:
                    return f"Could not rename the saved set: {exc}"
        cb.rename_group(group, new)
        if cb.active_set_name(project) == old:
            cb.set_active_set_name(project, new)
        self._schedule_refresh()
        return None

    # -- indicators ----------------------------------------------------------

    def _refresh(self):
        from qgis.core import QgsProject
        view = self._view()
        if view is not None:
            for group in cb.set_groups(QgsProject.instance()):
                if any(ind.property(_INDICATOR_PROPERTY) for ind in view.indicators(group)):
                    continue
                ind = QgsLayerTreeViewIndicator(view)
                ind.setProperty(_INDICATOR_PROPERTY, True)
                ind.setIcon(self._icon)
                ind.setToolTip("Context set — click to edit it in the Context browser")
                ind.clicked.connect(self._on_indicator_clicked)
                view.addIndicator(group, ind)
        self.setsChanged.emit()

    def _on_indicator_clicked(self, index):
        view = self._view()
        group = cb.set_group_of(view.index2node(index)) if view is not None else None
        if group is not None:
            self.openRequested.emit(cb.group_set_name(group))


# ---------------------------------------------------------------------------
# Dock
# ---------------------------------------------------------------------------

class ContextBrowserDock(QgsDockWidget):
    def __init__(self, iface, watcher: ContextSetWatcher, parent=None):
        super().__init__("Context browser", parent)
        self.setObjectName("ArchaeoTrenchContextBrowserDock")
        self._iface = iface
        self._watcher = watcher
        self._gpkg: str | None = None
        self._saved: dict = {}            # {set name: [contexts]} from the GeoPackage
        self._active: str = ""
        self._loading = False
        self._layer_boxes: dict = {}

        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(_APPLY_DELAY_MS)
        self._apply_timer.timeout.connect(self._apply)

        self._build_ui()
        watcher.setsChanged.connect(self._on_sets_changed)
        watcher.setSelected.connect(self.activate)
        watcher.projectChanged.connect(self.reload)
        self.reload()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        body = QWidget(self)
        layout = QVBoxLayout(body)

        # --- Sets on map
        sets_box = QGroupBox("Sets on map")
        sets_layout = QVBoxLayout(sets_box)
        self._sets_list = QListWidget()
        self._sets_list.setMaximumHeight(90)
        self._sets_list.currentItemChanged.connect(self._on_set_item_changed)
        sets_layout.addWidget(self._sets_list)

        row1 = QHBoxLayout()
        self._btn_add = QToolButton()
        self._btn_add.setText("Add")
        self._btn_add.setToolTip("Add a saved set to the map")
        self._btn_add.setPopupMode(TOOLBTN_INSTANT_POPUP)
        self._add_menu = QMenu(self._btn_add)
        self._add_menu.aboutToShow.connect(self._fill_add_menu)
        self._btn_add.setMenu(self._add_menu)
        row1.addWidget(self._btn_add)
        row1.addWidget(self._tool_button("New…", "Create a new, empty set on the map", self._new_set))
        self._btn_rename = self._tool_button("Rename…", "Rename the active set (also the saved one)", self._rename_set)
        self._btn_remove = self._tool_button("Remove", "Remove the active set from the map (the saved set is kept)", self._remove_set)
        row1.addWidget(self._btn_rename)
        row1.addWidget(self._btn_remove)
        row1.addStretch(1)
        sets_layout.addLayout(row1)

        row2 = QHBoxLayout()
        self._btn_save = self._tool_button("Save", "Save the ticked contexts in the active set", self._save_set)
        self._btn_revert = self._tool_button("Revert", "Discard unsaved changes of the active set", self._revert_set)
        row2.addWidget(self._btn_save)
        row2.addWidget(self._btn_revert)
        row2.addStretch(1)
        self._btn_more = QToolButton()
        self._btn_more.setText("More")
        self._btn_more.setPopupMode(TOOLBTN_INSTANT_POPUP)
        self._more_menu = QMenu(self._btn_more)
        self._more_menu.aboutToShow.connect(self._fill_more_menu)
        self._btn_more.setMenu(self._more_menu)
        row2.addWidget(self._btn_more)
        sets_layout.addLayout(row2)
        layout.addWidget(sets_box)

        # --- Contexts of the active set
        self._ctx_box = QGroupBox("Contexts")
        ctx_layout = QVBoxLayout(self._ctx_box)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search contexts…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_search)
        ctx_layout.addWidget(self._search)

        self._list = QListWidget()
        self._list.itemChanged.connect(self._on_item_changed)
        self._list.setMinimumHeight(160)
        ctx_layout.addWidget(self._list, 1)

        bulk = QHBoxLayout()
        bulk.addWidget(self._tool_button("All", "Tick all listed contexts (honours the search)", lambda: self._bulk("all")))
        bulk.addWidget(self._tool_button("None", "Untick all listed contexts (honours the search)", lambda: self._bulk("none")))
        bulk.addWidget(self._tool_button("Invert", "Invert the ticks of the listed contexts", lambda: self._bulk("invert")))
        bulk.addStretch(1)
        bulk.addWidget(self._tool_button("From map", "Tick the contexts of the features selected on the map", self._from_map))
        bulk.addWidget(self._tool_button("Zoom", "Zoom to the active set", self._zoom))
        ctx_layout.addLayout(bulk)

        self._layers_box = QGroupBox("Show in this set")
        self._layers_layout = QGridLayout(self._layers_box)
        ctx_layout.addWidget(self._layers_box)
        layout.addWidget(self._ctx_box, 1)

        # --- Status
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
    # State helpers
    # ------------------------------------------------------------------

    def _project(self):
        from qgis.core import QgsProject
        return QgsProject.instance()

    def _group(self):
        return cb.find_group(self._project(), self._active) if self._active else None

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

    def _reload_saved(self):
        try:
            self._saved = cb.read_all_sets(self._gpkg) if self._gpkg else {}
        except Exception:
            self._saved = {}

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    def reload(self):
        self._apply_timer.stop()
        project = self._project()
        self._gpkg = cb.find_gpkg_path(project)
        self._loading = True
        try:
            self._list.clear()
            if self._gpkg:
                try:
                    infos = cb.list_contexts(self._gpkg)
                except Exception as exc:
                    infos = []
                    self._status.setText(f"Could not read the GeoPackage: {exc}")
                for info in infos:
                    item = QListWidgetItem(info.label)
                    item.setData(USER_ROLE, info.context)
                    item.setToolTip(info.tooltip)
                    item.setFlags(item.flags() | ITEM_USER_CHECKABLE)
                    item.setCheckState(UNCHECKED)
                    self._list.addItem(item)
                self._apply_search(self._search.text())
        finally:
            self._loading = False
        self._reload_saved()
        self._active = cb.active_set_name(project)
        self._on_sets_changed()

    def _on_sets_changed(self):
        """Rebuild the "Sets on map" list; keep or pick the active set."""
        self._flush()
        self._reload_saved()
        project = self._project()
        groups = cb.set_groups(project)
        names = [cb.group_set_name(g) for g in groups]
        if self._active not in names:
            stored = cb.active_set_name(project)     # e.g. renamed in the Layers panel
            self._active = stored if stored in names else (names[0] if names else "")

        self._loading = True
        try:
            self._sets_list.clear()
            for group in groups:
                item = QListWidgetItem(group.name())
                item.setData(USER_ROLE, cb.group_set_name(group))
                item.setToolTip(
                    "Unsaved changes" if cb.group_dirty(group) else "Saved"
                )
                self._sets_list.addItem(item)
                if cb.group_set_name(group) == self._active:
                    self._sets_list.setCurrentItem(item)
        finally:
            self._loading = False
        self._load_active()

    def _load_active(self):
        project = self._project()
        group = self._group()
        if self._active:
            cb.set_active_set_name(project, self._active)
        self._set_checked(cb.group_contexts(group) if group is not None else [])
        self._rebuild_layer_switches(group)
        self._update_controls()

    def activate(self, name: str):
        """Make `name` the active set (from the list, the Layers panel or an indicator)."""
        if not name or name == self._active:
            return
        if self._apply_timer.isActive():
            self._apply_timer.stop()
            self._apply()
        self._active = name
        self._on_sets_changed()

    def _on_set_item_changed(self, current, _previous):
        if self._loading or current is None:
            return
        self.activate(current.data(USER_ROLE))

    def _rebuild_layer_switches(self, group):
        while self._layers_layout.count():
            w = self._layers_layout.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._layer_boxes.clear()
        if group is None:
            return
        labels = dict(cb.BROWSER_TABLES)
        for table, _label in cb.BROWSER_TABLES:
            visible = cb.table_visible(group, table)
            if visible is None:
                continue
            box = QCheckBox(labels[table])
            box.setChecked(visible)
            box.toggled.connect(lambda on, t=table: self._on_layer_toggled(t, on))
            n = len(self._layer_boxes)
            self._layers_layout.addWidget(box, n // 2, n % 2)
            self._layer_boxes[table] = box

    def _update_controls(self):
        group = self._group()
        has_gpkg = self._gpkg is not None
        has_group = group is not None
        dirty = has_group and cb.group_dirty(group)
        saved = has_group and self._active in self._saved

        for w in (self._btn_add, self._btn_more, self._sets_list):
            w.setEnabled(has_gpkg)
        self._btn_rename.setEnabled(has_group)
        self._btn_remove.setEnabled(has_group)
        self._btn_save.setEnabled(bool(dirty))
        self._btn_revert.setEnabled(bool(dirty and saved))
        self._ctx_box.setEnabled(has_gpkg and has_group)
        self._ctx_box.setTitle(f"Contexts of “{group.name()}”" if has_group else "Contexts")

        if not has_gpkg:
            self._status.setText("No trench GeoPackage in the current project.")
        elif not has_group:
            self._status.setText("Add a saved set or create a new one to start.")
        else:
            text = f"{len(self._checked_contexts())} of {self._list.count()} contexts in “{self._active}”"
            if dirty:
                text += " — unsaved" if saved else " — not saved yet"
            self._status.setText(text)

    # ------------------------------------------------------------------
    # Ticks
    # ------------------------------------------------------------------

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
        self._apply_timer.start()
        self._update_controls()

    def _apply(self):
        group = self._group()
        if group is None:
            return
        ticked = self._checked_contexts()
        saved = self._saved.get(self._active)
        dirty = saved is None or set(saved) != set(ticked)
        skipped = cb.set_group_contexts(self._project(), group, ticked, dirty)
        if skipped:
            self._iface.messageBar().pushWarning(
                "ArchaeoTrench",
                "Not filtered (layer in editing mode): " + ", ".join(skipped),
            )
        self._refresh_set_item()
        self._update_controls()

    def _refresh_set_item(self):
        group = self._group()
        for i in range(self._sets_list.count()):
            item = self._sets_list.item(i)
            if item.data(USER_ROLE) == self._active and group is not None:
                item.setText(group.name())
                item.setToolTip("Unsaved changes" if cb.group_dirty(group) else "Saved")

    def _flush(self):
        if self._apply_timer.isActive():
            self._apply_timer.stop()
            self._apply()

    # ------------------------------------------------------------------
    # Sets
    # ------------------------------------------------------------------

    def _fill_add_menu(self):
        self._add_menu.clear()
        self._reload_saved()
        on_map = {cb.group_set_name(g) for g in cb.set_groups(self._project())}
        if not self._saved:
            act = self._add_menu.addAction("No saved sets yet")
            act.setEnabled(False)
            return
        for name, contexts in self._saved.items():
            act = self._add_menu.addAction(f"{name}  ({len(contexts)})")
            if name in on_map:
                act.setEnabled(False)
                act.setToolTip("Already on the map")
            else:
                act.triggered.connect(lambda _=False, n=name: self._add_saved(n))

    def _add_saved(self, name):
        self._flush()
        self._reload_saved()
        if cb.find_group(self._project(), name) is not None:
            self.activate(name)
            return
        cb.add_set_group(self._project(), self._gpkg, name, self._saved.get(name, []), dirty=False)
        self._activate_new(name)

    def _activate_new(self, name):
        self._active = name
        self._on_sets_changed()

    def _ask_name(self, title, label, default=""):
        name, ok = QInputDialog.getText(self, title, label, text=default)
        return (name or "").strip() if ok else ""

    def _new_set(self):
        if not self._gpkg:
            return
        self._flush()
        name = self._ask_name("New set", "Set name (e.g. Phase III):")
        if not name:
            return
        self._reload_saved()
        if cb.find_group(self._project(), name) is not None:
            QMessageBox.information(self, "New set", f"“{name}” is already on the map.")
            self.activate(name)
            return
        if name in self._saved:
            QMessageBox.information(
                self, "New set",
                f"A saved set named “{name}” already exists: use Add to show it.",
            )
            return
        cb.add_set_group(self._project(), self._gpkg, name, [], dirty=True)
        self._activate_new(name)

    def _rename_set(self):
        group = self._group()
        if group is None:
            return
        self._flush()
        new = self._ask_name("Rename set", "New name:", self._active)
        if not new or new == self._active:
            return
        error = self._watcher.rename_set(group, new)
        if error:
            QMessageBox.warning(self, "Rename set", error)
            return
        self._reload_saved()
        self._active = new
        self._on_sets_changed()

    def _remove_set(self):
        group = self._group()
        if group is None:
            return
        self._flush()
        if cb.group_dirty(group):
            msg = (f"“{self._active}” has unsaved changes. Remove it from the map anyway?"
                   if self._active in self._saved else
                   f"“{self._active}” was never saved. Remove it from the map and lose it?")
            if QMessageBox.question(self, "Remove set", msg, MSGBOX_YES | MSGBOX_NO) != MSGBOX_YES:
                return
        cb.remove_group(self._project(), group)
        self._active = ""
        self._on_sets_changed()

    def _save_set(self):
        group = self._group()
        if group is None or not self._gpkg:
            return
        self._flush()
        contexts = self._checked_contexts()
        if not contexts:
            QMessageBox.information(self, "Save set", "Tick at least one context first.")
            return
        try:
            cb.save_set(self._gpkg, self._active, contexts)
        except Exception as exc:
            QMessageBox.critical(self, "Save set", f"Could not save the set: {exc}")
            return
        self._reload_saved()
        cb.set_group_contexts(self._project(), group, contexts, dirty=False)
        self._refresh_set_item()
        self._update_controls()

    def _revert_set(self):
        group = self._group()
        if group is None or self._active not in self._saved:
            return
        self._apply_timer.stop()
        contexts = self._saved[self._active]
        cb.set_group_contexts(self._project(), group, contexts, dirty=False)
        self._set_checked(contexts)
        self._refresh_set_item()
        self._update_controls()

    def _fill_more_menu(self):
        self._more_menu.clear()
        self._reload_saved()
        sub = self._more_menu.addMenu("Delete a saved set")
        if not self._saved:
            sub.setEnabled(False)
        for name in self._saved:
            act = sub.addAction(name)
            act.triggered.connect(lambda _=False, n=name: self._delete_saved(n))

    def _delete_saved(self, name):
        if QMessageBox.question(
            self, "Delete saved set",
            f"Delete the saved set “{name}” from the GeoPackage?\n"
            "The contexts themselves are not touched; if the set is on the map "
            "it stays there as an unsaved set.",
            MSGBOX_YES | MSGBOX_NO,
        ) != MSGBOX_YES:
            return
        self._flush()
        cb.delete_set(self._gpkg, name)
        self._reload_saved()
        group = cb.find_group(self._project(), name)
        if group is not None:
            cb.set_group_contexts(self._project(), group, cb.group_contexts(group), dirty=True)
        self._on_sets_changed()

    # ------------------------------------------------------------------
    # Map
    # ------------------------------------------------------------------

    def _from_map(self):
        found = cb.contexts_from_map_selection(self._project())
        if not found:
            self._iface.messageBar().pushInfo(
                "ArchaeoTrench", "No selected features with a context value."
            )
            return
        self._set_checked(set(self._checked_contexts()) | found)
        self._schedule_apply()

    def _zoom(self):
        group = self._group()
        if group is None:
            return
        self._flush()
        if not cb.zoom_to_group(self._iface, self._project(), group):
            self._iface.messageBar().pushInfo("ArchaeoTrench", "Nothing to zoom to.")

    def _on_layer_toggled(self, table, on):
        group = self._group()
        if group is not None:
            cb.set_table_visible(group, table, on)

    # ------------------------------------------------------------------
    # Teardown
    # ------------------------------------------------------------------

    def disconnect_watcher(self):
        for signal, slot in ((self._watcher.setsChanged, self._on_sets_changed),
                             (self._watcher.setSelected, self.activate),
                             (self._watcher.projectChanged, self.reload)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
