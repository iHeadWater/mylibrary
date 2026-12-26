import re

from hydrolitagent.common import Problem, clean


def safe_path(path):
    return (
        clean(path, 1024)
        and ":" not in path
        and "\\" not in path
        and all(part not in ("", ".", "..") for part in path.split("/"))
    )


def entries(catalog):
    if not (
        isinstance(catalog, dict)
        and type(catalog.get("schema_version")) is int
        and catalog["schema_version"] == 1
        and isinstance(catalog.get("topics"), list)
        and catalog["topics"]
    ):
        raise Problem("INVALID_CATALOG")
    slugs = set()
    paths = set()
    for entry in catalog["topics"]:
        if not isinstance(entry, dict):
            raise Problem("INVALID_CATALOG")
        slug, path = entry.get("slug"), entry.get("path")
        if not (
            clean(slug, 128)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug)
            and clean(entry.get("title"), 240)
            and safe_path(path)
            and entry.get("mapping") == path + "/mapping.toml"
            and slug not in slugs
            and path not in paths
        ):
            raise Problem("INVALID_CATALOG")
        slugs.add(slug)
        paths.add(path)
    return catalog["topics"]


def drive_flags(remote, my_drive):
    name, sep, folder = remote.partition(":") if isinstance(remote, str) else ("", "", "")
    if name != "gdrive" or not sep or (folder and not safe_path(folder)):
        raise Problem("INVALID_DRIVE")
    if my_drive and not folder:
        raise Problem("INVALID_DRIVE")
    return ("--drive-root-folder-id", "root") if my_drive else ()
