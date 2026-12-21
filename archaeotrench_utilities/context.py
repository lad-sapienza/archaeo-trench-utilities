"""Project helpers shared by several features: locating the trench GeoPackage
and reading the project type."""

from __future__ import annotations

from pathlib import Path


def get_project_type(project) -> str | None:
    """Read the project type from the aTrench_settings table of the project's GeoPackage."""
    gpkg_path = _find_gpkg_path(project)
    if not gpkg_path:
        return None
    from .deploy import read_setting
    return read_setting(gpkg_path, "project_type")


def _find_gpkg_path(project) -> str | None:
    from qgis.core import QgsVectorLayer

    fallback = None
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer):
            continue
        gpkg = layer.source().split("|")[0]
        if gpkg.endswith(".gpkg"):
            if Path(gpkg).name == "vectors.gpkg":
                return gpkg
            if fallback is None:
                fallback = gpkg
    return fallback
