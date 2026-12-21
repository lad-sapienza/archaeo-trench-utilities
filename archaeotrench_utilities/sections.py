"""Sections of a trench: model, naming and discovery.

A trench (which can also be a tomb or a site) has one plan GeoPackage
(``vectors.gpkg``) and any number of sections. **A section is its own
GeoPackage**, created from the ``section`` template, stored in the ``sections/``
folder of the trench and linked to it through ``aTrench_settings``:

    project_type = section
    trench_name  = <parent trench>
    section      = <section name>

The section name is free text but it is a strong identifier (part of the key
``(trench, section)`` in the central repository), so it is validated here: no
characters that are invalid in file names, at most ``MAX_NAME_LEN`` characters,
unique within the trench ignoring case.

Section Builder projects that were not created by this plugin (``sb_*`` tables
in any GeoPackage, no ``section`` setting) are still recognised and handled as
*legacy* sections: their per-section settings stay in project variables.

Pure functions (naming, settings) need no QGIS; project discovery imports it lazily.
"""

from __future__ import annotations

import re
import uuid as _uuid
from dataclasses import dataclass
from pathlib import Path

SECTION_TYPE = "section"
SECTIONS_DIR = "sections"
SETTING_SECTION = "section"
SETTING_TRENCH = "trench_name"
MAX_NAME_LEN = 30            # TEXT(30) in the template
SB_ANCHOR_TABLE = "sb_section_line"
LEGACY_NAME_VAR = "sb_section_name"
UUID_DEFAULT = "regexp_replace(uuid(), '[{}]', '')"

_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_BAD_FILE_CHARS = re.compile(r"[^A-Za-z0-9._-]")


# ---------------------------------------------------------------------------
# Naming
# ---------------------------------------------------------------------------

def validate_section_name(name) -> str:
    """Return the cleaned section name or raise ValueError with a readable message."""
    cleaned = (name or "").strip()
    if not cleaned:
        raise ValueError("Please enter a section name.")
    if len(cleaned) > MAX_NAME_LEN:
        raise ValueError(f"The section name is too long (maximum {MAX_NAME_LEN} characters).")
    bad = _BAD_NAME_CHARS.search(cleaned)
    if bad:
        raise ValueError(
            "The section name cannot contain these characters: \\ / : * ? \" < > | "
            "(it becomes part of a file name and of the central key)."
        )
    if cleaned.endswith("."):
        raise ValueError("The section name cannot end with a dot.")
    return cleaned


def same_name(a: str, b: str) -> bool:
    """Section names are unique ignoring case (macOS/Windows file systems are)."""
    return (a or "").strip().casefold() == (b or "").strip().casefold()


def section_file_stem(trench: str, section: str) -> str:
    """File stem of a section GeoPackage: ``{trench}-{section}`` made file-safe."""
    return f"{trench}-{_BAD_FILE_CHARS.sub('_', section)}"


def sections_dir(trench_dir) -> Path:
    return Path(trench_dir) / SECTIONS_DIR


def section_gpkg_path(trench_dir, trench: str, section: str) -> Path:
    return sections_dir(trench_dir) / f"{section_file_stem(trench, section)}.gpkg"


# ---------------------------------------------------------------------------
# Section GeoPackage settings
# ---------------------------------------------------------------------------

def section_info(gpkg_path) -> tuple[str, str] | None:
    """(trench, section) of a section GeoPackage, or None if it is not one."""
    from .deploy import read_setting
    if read_setting(gpkg_path, "project_type") != SECTION_TYPE:
        return None
    section = read_setting(gpkg_path, SETTING_SECTION)
    trench = read_setting(gpkg_path, SETTING_TRENCH)
    if not section or not trench:
        return None
    return trench, section


def identity_for_gpkg(gpkg_path) -> dict:
    """{'trench': …, 'section': …} for a section GeoPackage, {} for any other."""
    info = section_info(gpkg_path)
    return {"trench": info[0], "section": info[1]} if info else {}


def existing_section_names(trench_dir) -> list[str]:
    """Names of the sections already stored in the trench's ``sections/`` folder."""
    names = []
    folder = sections_dir(trench_dir)
    if not folder.is_dir():
        return names
    for gpkg in sorted(folder.glob("*.gpkg")):
        info = section_info(gpkg)
        if info:
            names.append(info[1])
    return names


def new_uuid() -> str:
    return str(_uuid.uuid4())


def apply_identity(feature, fields, identity: dict) -> None:
    """Fill uuid, trench and section of a feature created by code (when the fields exist)."""
    for name, value in (("uuid", new_uuid()), *identity.items()):
        idx = fields.indexOf(name)
        if idx >= 0:
            feature.setAttribute(idx, value)


# ---------------------------------------------------------------------------
# Creating a section
# ---------------------------------------------------------------------------

def create_section(trench_dir, trench: str, section: str, operator: str = "") -> Path:
    """Create the GeoPackage of a new section of ``trench``; return its path.

    Raises ValueError (name problems) or FileNotFoundError (template missing) or
    FileExistsError (the section already exists) with a message fit for the user.
    """
    from . import git_manager, schema as schema_mod
    from .deploy import write_project_settings, write_setting

    section = validate_section_name(section)
    for existing in existing_section_names(trench_dir):
        if same_name(existing, section):
            raise FileExistsError(
                f"The trench {trench} already has a section named “{existing}”."
            )

    src_schema = git_manager.get_template_dir(SECTION_TYPE) / "schema.sql"
    if not src_schema.exists():
        raise FileNotFoundError(
            f"Section template not found: {src_schema}\n"
            "Download or update the template from 'Template repository…'."
        )

    path = section_gpkg_path(trench_dir, trench, section)
    if path.exists():
        raise FileExistsError(
            f"{path.name} already exists in {path.parent} but is not registered "
            "as a section of this trench. Rename or remove it first."
        )
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        schema_mod.build_gpkg(str(src_schema), str(path))
        write_project_settings(path, SECTION_TYPE, trench, operator, str(src_schema))
        write_setting(path, SETTING_SECTION, section)
    except Exception:
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)
        raise
    return path


# ---------------------------------------------------------------------------
# Discovery in the QGIS project
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SectionRef:
    name: str
    gpkg: Path
    trench: str | None = None
    legacy: bool = False

    @property
    def label(self) -> str:
        return f"{self.trench} — {self.name}" if self.trench else self.name


def trench_context(project) -> dict | None:
    """The trench of an ATU plan project: {'trench', 'dir', 'gpkg', 'operator'}, else None."""
    from .context import _find_gpkg_path
    from .deploy import read_setting

    gpkg = _find_gpkg_path(project)
    if not gpkg or Path(gpkg).name != "vectors.gpkg":
        return None
    if (read_setting(gpkg, "project_type") or "plan") != "plan":
        return None
    trench = read_setting(gpkg, SETTING_TRENCH)
    if not trench:
        return None
    return {
        "trench": trench,
        "dir": Path(gpkg).parent,
        "gpkg": Path(gpkg),
        "operator": read_setting(gpkg, "operator") or "",
    }


def _layer_gpkg_and_table(layer) -> tuple[Path | None, str | None]:
    src = layer.source() if hasattr(layer, "source") else ""
    path = src.split("|")[0]
    if not path.lower().endswith(".gpkg"):
        return None, None
    m = re.search(r"layername=([^|]+)", src)
    return Path(path), (m.group(1) if m else None)


def list_sections(project) -> list[SectionRef]:
    """Sections present in the project (one per GeoPackage that has ``sb_section_line``)."""
    from qgis.core import QgsExpressionContextUtils, QgsVectorLayer

    legacy_name = QgsExpressionContextUtils.projectScope(project).variable(LEGACY_NAME_VAR)
    refs: dict[Path, SectionRef] = {}
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        gpkg, table = _layer_gpkg_and_table(layer)
        if gpkg is None or table != SB_ANCHOR_TABLE or gpkg in refs:
            continue
        info = section_info(gpkg)
        if info:
            refs[gpkg] = SectionRef(name=info[1], gpkg=gpkg, trench=info[0])
        else:
            refs[gpkg] = SectionRef(name=legacy_name or gpkg.stem, gpkg=gpkg, legacy=True)
    return sorted(refs.values(), key=lambda r: r.label.casefold())


def ref_for_layer(refs: list[SectionRef], layer) -> SectionRef | None:
    """The section a layer belongs to, if any (to preselect it in dialogs)."""
    if layer is None:
        return None
    gpkg, _ = _layer_gpkg_and_table(layer)
    for ref in refs:
        if ref.gpkg == gpkg:
            return ref
    return None


def is_section_layer(layer) -> bool:
    gpkg, _ = _layer_gpkg_and_table(layer)
    return gpkg is not None and section_info(gpkg) is not None


# ---------------------------------------------------------------------------
# Per-section settings (DEMs, sampling interval, offset…)
# ---------------------------------------------------------------------------

def get_setting(ref: SectionRef, key: str, project=None) -> str | None:
    """Value of a per-section setting.

    Sections keep it in their own GeoPackage. When a section has none yet, the
    project variable of the same name (the last value used anywhere) is the
    default, so a new section starts from what the previous one used.
    """
    from qgis.core import QgsExpressionContextUtils, QgsProject
    from .deploy import read_setting

    if not ref.legacy:
        value = read_setting(ref.gpkg, key)
        if value not in (None, ""):
            return value
    project = project or QgsProject.instance()
    return QgsExpressionContextUtils.projectScope(project).variable(key) or None


def set_setting(ref: SectionRef, key: str, value: str, project=None) -> None:
    from qgis.core import QgsExpressionContextUtils, QgsProject
    from .deploy import write_setting

    if not ref.legacy:
        write_setting(ref.gpkg, key, value)
    QgsExpressionContextUtils.setProjectVariable(project or QgsProject.instance(), key, value)


# ---------------------------------------------------------------------------
# Styles and field defaults of the template layers of a section
# ---------------------------------------------------------------------------

def _quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def apply_identity_defaults(layer) -> None:
    """Default values for uuid, trench and section on a layer of a section GeoPackage.

    Done in code and after the QML is loaded: the same QML serves every section,
    so it cannot carry the name of one.
    """
    from qgis.core import QgsDefaultValue

    gpkg, _ = _layer_gpkg_and_table(layer)
    identity = identity_for_gpkg(gpkg) if gpkg else {}
    if not identity:
        return
    fields = layer.fields()
    for name, expression in (
        ("uuid", UUID_DEFAULT),
        ("trench", _quote(identity["trench"])),
        ("section", _quote(identity["section"])),
    ):
        idx = fields.indexOf(name)
        if idx >= 0:
            layer.setDefaultValueDefinition(idx, QgsDefaultValue(expression))


def apply_template_style(layer, style_set: str | None = None) -> Path | None:
    """Load the section template QML for the layer's table, then restore the defaults.

    Returns the QML used, or None when the template has none for this table
    (e.g. sb_* tables, styled by the plugin's own bundled QMLs).
    """
    from . import git_manager

    _, table = _layer_gpkg_and_table(layer)
    if not table:
        return None
    root = git_manager.get_template_dir(SECTION_TYPE) / "styles"
    for name in (style_set, "default"):
        if not name:
            continue
        qml = root / name / f"{table}.qml"
        if qml.exists():
            layer.loadNamedStyle(str(qml))
            apply_identity_defaults(layer)
            return qml
    apply_identity_defaults(layer)
    return None
