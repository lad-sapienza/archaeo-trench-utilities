"""Set up the central repository: install/update the schema, register trenches (administrator)."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .compat import BTN_CANCEL, BTN_CLOSE, BTN_OK, BTN_ROLE_ACTION, HORIZONTAL, MSGBOX_NO, MSGBOX_YES
from . import central, central_admin
from .central_widgets import ConnectionBar


class RegisterTrenchDialog(QDialog):
    def __init__(self, trench="", site="", pattern="", label="", sec_pattern="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Register trench")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.trench = QLineEdit(trench)
        self.trench.setPlaceholderText("code, exactly as in the GeoPackage, e.g. 2025-01")
        self.site = QLineEdit(site)
        self.site.setPlaceholderText("e.g. caj, basilica (informational)")
        self.pattern = QLineEdit(pattern)
        self.pattern.setPlaceholderText("regular expression, e.g. BAS-[0-9]+  (empty = no check)")
        self.sec_pattern = QLineEdit(sec_pattern)
        self.sec_pattern.setPlaceholderText("regular expression for NEW section names, e.g. [NESW]  (empty = free)")
        self.label = QLineEdit(label)
        self.label.setPlaceholderText("optional description")
        form.addRow("Trench code:", self.trench)
        form.addRow("Site:", self.site)
        form.addRow("Context numbering:", self.pattern)
        form.addRow("Section names:", self.sec_pattern)
        form.addRow("Description:", self.label)
        lay.addLayout(form)
        note = QLabel("The numbering is a regular expression matched against the whole context "
                      "number of every feature of the trench. Section names are free text (unique in the trench, "
                      "ignoring case); a pattern only restricts the names of sections published from now "
                      "on. Registering an existing code updates it.")
        note.setWordWrap(True)
        note.setStyleSheet("color: grey;")
        lay.addWidget(note)
        buttons = QDialogButtonBox(BTN_OK | BTN_CANCEL, HORIZONTAL, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


class CentralAdminDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self._iface = iface
        self._state = None
        self.setWindowTitle("ArchaeoTrench — Set up the central repository")
        self.setMinimumWidth(620)
        self._build_ui()
        self._refresh()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        intro = QLabel("For the person who administers the server. The plugin works only "
                       "inside the schema <b>gis</b> of the chosen connection: it creates tables and "
                       "functions there, and nothing else. It does not create schemas, extensions or "
                       "roles, never drops anything and does not touch other schemas (e.g. BraDypUS). "
                       "PostGIS and the schema must be provided by the server set-up.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self._bar = ConnectionBar(self._iface, self)
        self._bar.changed.connect(self._on_bar_changed)
        lay.addWidget(self._bar)

        self._text = QLabel("")
        self._text.setWordWrap(True)
        lay.addWidget(self._text)

        self._table = QTableWidget(0, 7)
        self._table.setHorizontalHeaderLabels(["Trench", "Site", "Numbering", "Revision", "Held by", "Sections", "Section names"])
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch
            if hasattr(QHeaderView, "ResizeMode") else QHeaderView.Stretch)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers
            if hasattr(QTableWidget, "EditTrigger") else QTableWidget.NoEditTriggers)
        self._table.setMinimumHeight(140)
        self._table.itemDoubleClicked.connect(lambda _i: self._on_register(edit=True))
        lay.addWidget(self._table)
        hint = QLabel("Double-click a trench to edit it.")
        hint.setStyleSheet("color: grey;")
        lay.addWidget(hint)

        buttons = QDialogButtonBox(BTN_CLOSE, HORIZONTAL, self)
        self._btn_refresh = buttons.addButton("Refresh", BTN_ROLE_ACTION)
        self._btn_install = buttons.addButton("Install / update schema…", BTN_ROLE_ACTION)
        self._btn_register = buttons.addButton("Register trench…", BTN_ROLE_ACTION)
        self._btn_refresh.clicked.connect(self._refresh)
        self._btn_install.clicked.connect(self._on_install)
        self._btn_register.clicked.connect(lambda: self._on_register(edit=False))
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    # ------------------------------------------------------------------

    def _on_bar_changed(self):
        if hasattr(self, "_btn_refresh"):
            self._refresh()

    def _enable(self):
        conn = bool(self._bar.connection())
        installed = bool(self._state and self._state["installed"])
        self._btn_refresh.setEnabled(conn)
        self._btn_install.setEnabled(conn and bool(self._state) and not self._state.get("problem"))
        self._btn_register.setEnabled(conn and installed)

    def _refresh(self):
        conn = self._bar.connection()
        self._table.setRowCount(0)
        self._state = None
        if not conn:
            self._text.setText("")
            self._enable()
            return
        try:
            st = central_admin.repository_state(conn)
        except central.CentralError as e:
            self._text.setText("<span style='color:#b00020'>%s</span>" % e)
            self._enable()
            return
        self._state = st
        tmpl = central_admin.template_version()
        if st.get("problem"):
            self._text.setText("Connected as <b>%s</b>.<br><span style='color:#b00020'>%s</span>" % (
                st["user"], str(st["problem"][1]).replace("\n", "<br>")))
            self._enable()
            return
        if not st["installed"]:
            msg = ("Connected as <b>%s</b>. The central repository is <b>not installed</b> on this "
                   "server yet." % st["user"])
        else:
            msg = "Connected as <b>%s</b>. Installed: schema version <b>%s</b>, script revision %s" % (
                st["user"], st["schema_version"], st["script_revision"])
            if central_admin.needs_update(st):
                msg += " — <b>an update is available</b> (this plugin has revision %s)." % st["bundled_revision"]
            else:
                msg += " (up to date)."
            if tmpl and st["schema_version"] != tmpl:
                msg += ("<br><span style='color:#b00020'>The local template is version %s: publishing "
                        "needs both to be equal. Use <i>Install / update</i> if the template is the "
                        "one to follow.</span>" % tmpl)
        self._text.setText(msg)
        self._table.setRowCount(len(st["trenches"]))
        for r, t in enumerate(st["trenches"]):
            for c, v in enumerate((t["trench"], t["site"], t["ctx_pattern"], str(t["revision"]), t["lock"],
                       str(t["sections"]), t["sec_pattern"])):
                self._table.setItem(r, c, QTableWidgetItem(v))
        self._enable()

    def _on_install(self):
        conn = self._bar.connection()
        if not conn or self._state is None:
            return
        st = self._state
        version = central_admin.template_version()
        if not version:
            QMessageBox.warning(self, "Template", "The template is not set up on this computer: "
                                "use Template repository… first, then try again.")
            return
        from . import git_manager
        commit = git_manager.get_head_hash()
        what = "Install the central repository" if not st["installed"] else "Update the central repository"
        lines = ["%s on %s as %s." % (what, central.connection_identity(conn), st["user"]), "",
                 "Only inside the schema 'gis': it creates what is missing and replaces its functions; "
                 "no schema, extension or role is created, nothing is dropped, other schemas are not touched.",
                 "", "It will record template version %s%s." % (version, " (commit %s)" % commit if commit else "")]
        if st["installed"] and st["schema_version"] not in (None, version):
            lines += ["", "The recorded version changes from %s to %s: trenches published with the "
                          "old one must be brought up to date with Sync from template before "
                          "their next publish." % (st["schema_version"], version)]
        lines += ["", "Continue?"]
        ans = QMessageBox.question(self, what, "\n".join(lines), MSGBOX_YES | MSGBOX_NO, MSGBOX_NO)
        if ans != MSGBOX_YES:
            return
        QApplication.setOverrideCursor(self.cursor())
        try:
            res = central_admin.install(conn, version, commit,
                                          central_admin.template_version("section"))
        except central.CentralError as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Not installed", str(e))
            return
        QApplication.restoreOverrideCursor()
        self._refresh()
        QMessageBox.information(self, "Done", "The central repository is %s (template version %s)." % (
            "installed" if res["first_install"] else "up to date", version))

    def _on_register(self, edit=False):
        conn = self._bar.connection()
        if not conn or not (self._state and self._state["installed"]):
            return
        trench = site = pattern = sec_pattern = ""
        if edit and self._table.currentRow() >= 0:
            t = self._state["trenches"][self._table.currentRow()]
            trench, site, pattern, sec_pattern = t["trench"], t["site"], t["ctx_pattern"], t["sec_pattern"]
        else:
            from qgis.core import QgsProject
            from .context import _find_gpkg_path
            gpkg = _find_gpkg_path(QgsProject.instance())
            if gpkg:
                trench = central.project_trench(gpkg)
        dlg = RegisterTrenchDialog(trench, site, pattern, sec_pattern=sec_pattern, parent=self)
        from .compat import exec_dialog
        if not exec_dialog(dlg):
            return
        try:
            res = central_admin.register_trench(conn, dlg.trench.text(), dlg.site.text(),
                                                dlg.pattern.text(), dlg.label.text(),
                                                dlg.sec_pattern.text()
                                                if int(self._state.get("script_revision") or 0) >= 5 else None)
        except central.CentralError as e:
            QMessageBox.warning(self, "Register trench", str(e))
            return
        self._refresh()
