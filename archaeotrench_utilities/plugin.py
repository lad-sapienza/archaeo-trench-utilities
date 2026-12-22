"""Main QGIS plugin class for ArchaeoTrench Utilities."""

from __future__ import annotations

import os

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMenu, QToolButton

from .compat import exec_dialog, TOOLBTN_MENU_POPUP
from .icons import themed_icon

_ICON = QIcon(os.path.join(os.path.dirname(__file__), "icon.png"))


class ArchaeoTrenchPlugin:
    def __init__(self, iface):
        self._iface = iface
        self._actions: list = []
        self._template_actions: list = []   # disabled until template is available
        self._menu: QMenu | None = None
        self._toolbar = None
        self._sb_menu: QMenu | None = None
        self._central_menu: QMenu | None = None
        self._central_btn = None
        self._quota_manager = None
        self._cb_dock = None
        self._cb_action: QAction | None = None
        self._cb_watcher = None

    # ------------------------------------------------------------------
    # QGIS plugin lifecycle
    # ------------------------------------------------------------------

    def initGui(self):
        from .quota import QuotaManager
        self._quota_manager = QuotaManager(self._iface)
        from .dock_context_browser import ContextSetWatcher
        self._cb_watcher = ContextSetWatcher(self._iface)
        self._cb_watcher.openRequested.connect(self._open_context_browser_on)

        plugins_menu = self._iface.pluginMenu()
        self._menu = QMenu("ArchaeoTrench Utilities", self._iface.mainWindow())
        self._menu.setIcon(_ICON)
        plugins_menu.addMenu(self._menu)

        self._toolbar = self._iface.addToolBar("ArchaeoTrench Utilities")
        self._toolbar.setObjectName("ArchaeoTrenchUtilitiesToolBar")

        self._template_actions.append(self._add_action(
            "Deploy new trench…",
            "Create a new trench QGIS project from the template",
            self.run_deploy,
            "shovel",
        ))
        self._template_actions.append(self._add_action(
            "Settings…",
            "View and edit project and template repository settings",
            self.run_settings,
            "settings",
        ))
        self._menu.addSeparator()
        self._toolbar.addSeparator()
        self._cb_action = self._add_action(
            "Context browser",
            "Show or hide the panel that filters contexts, elevations and detail by ticking contexts",
            self.toggle_context_browser,
            "stack-2",
        )
        self._cb_action.setCheckable(True)
        self._add_action(
            "Auto-elevation…",
            "Activate automatic DEM-based elevation population for the elevations layer",
            self.run_quota,
            "mountain",
        )
        self._menu.addSeparator()
        self._toolbar.addSeparator()
        self._template_actions.append(self._add_action(
            "Sync from template…",
            "Update existing trench GeoPackages and styles from the current template",
            self.run_sync,
            "refresh",
        ))
        self._template_actions.append(self._add_action(
            "Save schema to template…",
            "Export the current project's GeoPackage schema and styles to the plugin template",
            self.run_export_schema,
            "database-export",
        ))
        self._menu.addSeparator()
        self._toolbar.addSeparator()
        self._add_action(
            "Template repository…",
            "Download or update the template, and publish changes to GitHub",
            self.run_publish,
            "brand-git",
        )

        # Central repository (PostGIS synchronisation point)
        self._central_menu = QMenu("Central repository", self._iface.mainWindow())
        self._central_menu.setIcon(themed_icon("cloud-upload"))
        self._menu.addMenu(self._central_menu)
        def central_action(icon, text, tip, callback):
            act = QAction(themed_icon(icon), text, self._iface.mainWindow())
            act.setToolTip("Central repository — " + tip)
            act.triggered.connect(callback)
            self._central_menu.addAction(act)
            self._actions.append(act)
            return act

        act_prepare = central_action(
            "cloud-upload", "Prepare trench…",
            "add uuid/trench columns and fill them in an existing trench GeoPackage",
            self.run_central_prepare)
        act_status = central_action(
            "lock", "Status and lock…",
            "central revision, who holds the trench, local changes; take or release the soft lock",
            self.run_central_status)
        act_download = central_action(
            "cloud-download", "Download trench…",
            "replace this trench's features with the central PostGIS copy (backup first)",
            self.run_central_download)
        act_publish = central_action(
            "cloud-upload", "Publish trench…",
            "check and send this trench's GeoPackage to the central PostGIS repository",
            self.run_central_publish)
        act_setup = central_action(
            "settings", "Set up repository…",
            "install or update the central schema on the server and register trenches (administrator)",
            self.run_central_admin)

        self._toolbar.addSeparator()
        # Split button: click → Status and lock (read only); arrow → all central actions
        central_btn = QToolButton()
        central_btn.setPopupMode(TOOLBTN_MENU_POPUP)
        central_btn.setDefaultAction(act_status)
        central_drop = QMenu(central_btn)
        for act in (act_status, act_download, act_publish, act_prepare, act_setup):
            central_drop.addAction(act)
        central_btn.setMenu(central_drop)
        self._toolbar.addWidget(central_btn)
        self._central_btn = central_btn

        # Section Builder submenu — independent of the ATU template system
        self._menu.addSeparator()
        self._toolbar.addSeparator()
        self._sb_menu = QMenu("Section Builder", self._iface.mainWindow())
        self._sb_menu.setIcon(themed_icon("section-sign"))
        self._menu.addMenu(self._sb_menu)

        act_sb_new = self._add_sb_action(
            "New section…",
            "Add a section to this trench (its own GeoPackage, linked to the trench) and its layers to the project",
            self.run_sb_project,
            "square-plus",
        )
        act_sb_dems = self._add_sb_action(
            "Manage DEMs…",
            "Register which raster layers are sampled as DEMs by a section",
            self.run_sb_dems,
            "chart-line",
        )
        act_sb_gen = self._add_sb_action(
            "Generate section…",
            "Sample all DEMs registered for a section along its section line and build sb_section_ln",
            self.run_sb_generate,
            "vector-spline",
        )
        act_sb_elev = self._add_sb_action(
            "Populate elevation labels…",
            "Auto-fill elev field on sb_section_elevations from nearest point on sb_section_ln",
            self.run_sb_elevations,
            "tag",
        )
        act_sb_offset = self._add_sb_action(
            "Create offset polygon…",
            "Build a filled polygon in sb_section_plg from selected sb_section_ln segments",
            self.run_sb_offset_poly,
            "section-area",
        )

        # Split button: click → Generate; arrow → all SB actions
        sb_btn = QToolButton()
        sb_btn.setPopupMode(TOOLBTN_MENU_POPUP)
        sb_btn.setDefaultAction(act_sb_gen)
        sb_drop = QMenu(sb_btn)
        sb_drop.addAction(act_sb_new)
        sb_drop.addAction(act_sb_dems)
        sb_drop.addAction(act_sb_gen)
        sb_drop.addAction(act_sb_elev)
        sb_drop.addAction(act_sb_offset)
        sb_btn.setMenu(sb_drop)
        self._toolbar.addWidget(sb_btn)
        self._sb_btn = sb_btn

        self._update_actions_state()

    def unload(self):
        if self._quota_manager:
            try:
                self._quota_manager.deactivate()
            except Exception:
                pass
        if self._cb_dock is not None:
            self._cb_dock.disconnect_watcher()
            self._iface.removeDockWidget(self._cb_dock)
            self._cb_dock.deleteLater()
            self._cb_dock = None
        if self._cb_watcher is not None:
            self._cb_watcher.disconnect_all()
            self._cb_watcher.deleteLater()
            self._cb_watcher = None
        self._cb_action = None
        if self._toolbar:
            self._iface.mainWindow().removeToolBar(self._toolbar)
            self._toolbar.deleteLater()
            self._toolbar = None
        if self._menu:
            self._iface.pluginMenu().removeAction(self._menu.menuAction())
            self._menu = None
        self._sb_menu = None
        self._central_menu = None
        self._central_btn = None
        self._actions.clear()
        self._template_actions.clear()

    # ------------------------------------------------------------------
    # State management
    # ------------------------------------------------------------------

    def _update_actions_state(self):
        from . import git_manager
        available = git_manager.is_template_available()
        for action in self._template_actions:
            action.setEnabled(available)

    # ------------------------------------------------------------------
    # Action runners
    # ------------------------------------------------------------------

    def run_deploy(self):
        from .dialog_deploy import DeployDialog
        exec_dialog(DeployDialog(self._iface, self._iface.mainWindow()))

    def run_sync(self):
        from .dialog_sync import SyncDialog
        exec_dialog(SyncDialog(self._iface.mainWindow()))

    def toggle_context_browser(self, checked: bool = True):
        from .compat import RIGHT_DOCK_AREA
        if self._cb_dock is None:
            from .dock_context_browser import ContextBrowserDock
            self._cb_dock = ContextBrowserDock(self._iface, self._cb_watcher, self._iface.mainWindow())
            self._iface.addDockWidget(RIGHT_DOCK_AREA, self._cb_dock)
            self._cb_dock.visibilityChanged.connect(self._on_cb_visibility)
        self._cb_dock.setUserVisible(bool(checked))
        if checked:
            self._cb_dock.reload()

    def _open_context_browser_on(self, set_name: str):
        """A set group indicator was clicked: show the dock on that set."""
        self.toggle_context_browser(True)
        self._cb_dock.activate(set_name)

    def _on_cb_visibility(self, visible: bool):
        if self._cb_action is not None and self._cb_dock is not None:
            self._cb_action.setChecked(self._cb_dock.isUserVisible())

    def run_settings(self):
        from .dialog_settings import SettingsDialog
        exec_dialog(SettingsDialog(self._iface, self._iface.mainWindow()))

    def run_quota(self):
        from .dialog_quota import QuotaDialog
        exec_dialog(QuotaDialog(self._quota_manager, self._iface.mainWindow()))

    def run_export_schema(self):
        from .dialog_export_schema import ExportSchemaDialog
        exec_dialog(ExportSchemaDialog(self._iface.mainWindow()))

    def run_publish(self):
        from .dialog_publish import PublishDialog
        exec_dialog(PublishDialog(self._iface.mainWindow()))
        self._update_actions_state()   # re-enable actions if setup just completed

    def run_central_prepare(self):
        from .dialog_central_prepare import CentralPrepareDialog
        exec_dialog(CentralPrepareDialog(self._iface, self._iface.mainWindow()))

    def run_central_publish(self):
        from .dialog_central_publish import CentralPublishDialog
        exec_dialog(CentralPublishDialog(self._iface, self._iface.mainWindow()))

    def run_central_admin(self):
        from .dialog_central_admin import CentralAdminDialog
        exec_dialog(CentralAdminDialog(self._iface, self._iface.mainWindow()))

    def run_central_status(self):
        from .dialog_central_status import CentralStatusDialog
        exec_dialog(CentralStatusDialog(self._iface, self._iface.mainWindow()))

    def run_central_download(self):
        from .dialog_central_download import CentralDownloadDialog
        exec_dialog(CentralDownloadDialog(self._iface, self._iface.mainWindow()))

    # ------------------------------------------------------------------
    # Section Builder runners
    # ------------------------------------------------------------------

    def run_sb_project(self):
        from .dialog_sb_project import SbProjectDialog
        exec_dialog(SbProjectDialog(self._iface, self._iface.mainWindow()))

    def run_sb_dems(self):
        from .dialog_sb_dems import SbDemsDialog
        exec_dialog(SbDemsDialog(self._iface, self._iface.mainWindow()))

    def run_sb_generate(self):
        from .dialog_sb_generate import SbGenerateDialog
        exec_dialog(SbGenerateDialog(self._iface, self._iface.mainWindow()))

    def run_sb_elevations(self):
        from .dialog_sb_elevations import SbElevationsDialog
        exec_dialog(SbElevationsDialog(self._iface, self._iface.mainWindow()))

    def run_sb_offset_poly(self):
        from .dialog_sb_offset_poly import SbOffsetPolyDialog
        exec_dialog(SbOffsetPolyDialog(self._iface, self._iface.mainWindow()))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _add_action(self, text: str, tooltip: str, callback, icon_name: str | None = None) -> QAction:
        icon = themed_icon(icon_name) if icon_name else _ICON
        action = QAction(icon, text, self._iface.mainWindow())
        action.setToolTip(tooltip)
        action.triggered.connect(callback)
        self._menu.addAction(action)
        self._toolbar.addAction(action)
        self._actions.append(action)
        return action

    def _add_sb_action(self, text: str, tooltip: str, callback, icon_name: str | None = None) -> QAction:
        """Add an action to the Section Builder submenu only (toolbar via split button)."""
        icon = themed_icon(icon_name) if icon_name else _ICON
        action = QAction(icon, text, self._iface.mainWindow())
        action.setToolTip(f"Section Builder — {tooltip}")
        action.triggered.connect(callback)
        self._sb_menu.addAction(action)
        self._actions.append(action)
        return action
