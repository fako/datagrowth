from __future__ import annotations

import re
import shutil
import tarfile
import warnings
from pathlib import Path

import yaml
from invoke.collection import Collection
from invoke.tasks import task


MANIFEST_NAME = "manifest.yml"
DEFAULT_TARGET = "v1"
PACKAGE_NAME = "datagrowth"
VERSION_PATTERN = re.compile(
    r"^(?P<prefix>[^\S\r\n]*VERSION[^\S\r\n]*=[^\S\r\n]*)(?P<quote>['\"]).*?(?P=quote)(?P<suffix>[^\S\r\n]*)$",
    re.MULTILINE,
)


def _collect_includes(datagrowth: Path, patterns: list[str]) -> set[Path]:
    files: set[Path] = set()
    for pattern in patterns:
        paths = sorted(
            p for p in datagrowth.glob(pattern)
            if p.is_file() and p.name != "__init__.py" and "__pycache__" not in p.parts
        )  # glue __init__.py: maintain under bundle only; skip bytecode dirs
        if not paths:
            warnings.warn(f"Include pattern matched no files: {pattern!r}", stacklevel=2)
        for path in paths:
            files.add(path.resolve())
    return files


def _copy_file(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def _set_bundle_version(repo: Path, bundle_root: Path, version_data: dict[str, str]) -> None:
    version_file = version_data.get("file")
    bundle_version = version_data.get("bundle_version")
    if not version_file or not isinstance(version_file, str):
        raise ValueError("version.file must be a non-empty string")
    if not bundle_version or not isinstance(bundle_version, str):
        raise ValueError("version.bundle_version must be a non-empty string")

    target = bundle_root / version_file
    if not target.is_file():
        raise FileNotFoundError(f"Version source missing in bundle: {target}")

    def _replace(match: re.Match[str]) -> str:
        return f"{match.group('prefix')}\"{bundle_version}\"{match.group('suffix')}"

    content = target.read_text(encoding="utf-8")
    updated, count = VERSION_PATTERN.subn(_replace, content, count=1)
    if count == 0:
        raise ValueError(f"Could not find VERSION assignment in: {target}")
    target.write_text(updated, encoding="utf-8")
    print("Version:")
    print(f"  {target.relative_to(repo)} -> VERSION={bundle_version}")


def build_bundle(repo: Path, bundle_root: Path) -> None:
    bundle_root = bundle_root.resolve()
    manifest_path = bundle_root / MANIFEST_NAME

    # --- Load manifest ---
    with manifest_path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Manifest root must be a mapping: {manifest_path}")

    # --- Includes and renames ---
    includes = data.get("includes") or []
    if not isinstance(includes, list):
        raise TypeError("includes must be a list of glob patterns")
    raw_renames = data.get("renames")
    if raw_renames is None:
        renames: dict[str, str] = {}
    elif not isinstance(raw_renames, dict):
        raise TypeError("renames must be a mapping of source -> dest paths")
    else:
        renames = {str(k).replace("\\", "/"): str(v).replace("\\", "/") for k, v in raw_renames.items()}

    # --- Source and output roots (cwd is assumed to be the repo root) ---
    datagrowth = (repo / "datagrowth").resolve()
    if not datagrowth.is_dir():
        raise FileNotFoundError(f"Missing datagrowth package directory: {datagrowth}")

    # --- Files matched by include globs (under datagrowth/) ---
    include_files = _collect_includes(datagrowth, [str(p) for p in includes])

    print(f"Bundle output: {bundle_root.relative_to(repo)}")
    print("Includes:")
    # --- Copy includes to default destinations; skip sources that are only handled by renames ---
    for path in sorted(include_files, key=lambda p: str(p)):
        rel = path.relative_to(datagrowth).as_posix()
        if rel in renames:
            continue
        dest = bundle_root.joinpath(*Path(rel).parts)
        _copy_file(path, dest)
        print(f"  datagrowth/{rel} -> {dest.relative_to(repo)}")

    # --- Copy explicit renames (__init__.py allowed here; includes still skip it implicitly) ---
    rename_pairs = sorted(renames.items(), key=lambda item: item[0])
    if rename_pairs:
        print("Renames:")
    for src_rel, dest_rel in rename_pairs:
        src = datagrowth / src_rel
        if not src.is_file():
            raise FileNotFoundError(f"Rename source missing: {src}")
        dest = bundle_root / dest_rel
        _copy_file(src, dest)
        print(f"  datagrowth/{src_rel} -> {dest.relative_to(repo)}")

    # --- Optional version replacement in copied files ---
    version = data.get("version")
    if version is not None:
        if not isinstance(version, dict):
            raise TypeError("version must be a mapping with file and bundle_version")
        _set_bundle_version(repo, bundle_root, version)

    # --- Optional requirements file into the bundle ---
    req = data.get("requirements")
    if req:
        if not isinstance(req, dict):
            raise TypeError("requirements must be a mapping with copy_from and dest")
        copy_from = req.get("copy_from")
        dest_name = req.get("dest", "requirements.txt")
        if not copy_from:
            raise ValueError("requirements.copy_from is required when requirements is set")
        src_req = (repo / copy_from).resolve()
        if not src_req.is_file():
            raise FileNotFoundError(f"Requirements source missing: {src_req}")
        req_dest = bundle_root / dest_name
        _copy_file(src_req, req_dest)
        print("Requirements:")
        print(f"  {src_req.relative_to(repo)} -> {req_dest.relative_to(repo)}")


def clean_bundle(bundle_root: Path) -> None:
    if not bundle_root.is_dir():
        return
    for path in bundle_root.rglob("*"):
        if not path.is_file():
            continue
        if path.name == "__init__.py":
            continue
        if path.name == "pydantic.py":  # transition packages and real module renames to base.py
            continue
        if path.suffix.lower() == ".md":
            continue
        if path.name == MANIFEST_NAME:
            continue
        path.unlink()


@task(help={
    "target": (
        f"Bundle directory under repo root (default: {DEFAULT_TARGET}); "
        f"manifest is <target>/{MANIFEST_NAME}"
    ),
})
def build(ctx, target: str = DEFAULT_TARGET) -> None:
    """Copy datagrowth subset and optional requirements into the bundle per manifest.yml."""
    del ctx
    repo = Path.cwd()
    bundle_root = (repo / target).resolve()
    manifest_path = bundle_root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    build_bundle(repo, bundle_root)


@task(help={
    "target": f"Bundle directory to clean (default: {DEFAULT_TARGET})",
})
def clean(ctx, target: str = DEFAULT_TARGET) -> None:
    """Remove bundled files under the target except __init__.py, *.md, and manifest.yml."""
    del ctx
    clean_bundle((Path.cwd() / target).resolve())


def read_bundle_version(bundle_root: Path) -> str:
    with (bundle_root / MANIFEST_NAME).open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    version = data.get("version") if isinstance(data, dict) else None
    bundle_version = version.get("bundle_version") if isinstance(version, dict) else None
    if not bundle_version or not isinstance(bundle_version, str):
        raise ValueError(f"version.bundle_version must be a non-empty string in: {bundle_root / MANIFEST_NAME}")
    return bundle_version


def publish_bundle(repo: Path, bundle_root: Path, package_name: str = PACKAGE_NAME) -> Path:
    version = read_bundle_version(bundle_root)
    archive = repo / f"{package_name}-v{version}.tar.gz"

    def _exclude_bytecode(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        parts = Path(info.name).parts
        if "__pycache__" in parts or info.name.endswith((".pyc", ".pyo")):
            return None
        return info

    with tarfile.open(archive, "w:gz") as tar:
        tar.add(bundle_root, arcname=package_name, filter=_exclude_bytecode)
    print(f"Published: {bundle_root.relative_to(repo)} -> {archive.relative_to(repo)} (as {package_name}/)")
    return archive


@task(help={
    "target": f"Bundle directory to archive (default: {DEFAULT_TARGET})",
})
def publish(ctx, target: str = DEFAULT_TARGET) -> None:
    """Archive the bundle as <repo>/datagrowth-v<version>.tar.gz with the directory renamed to datagrowth."""
    del ctx
    repo = Path.cwd()
    bundle_root = (repo / target).resolve()
    if not (bundle_root / MANIFEST_NAME).is_file():
        raise FileNotFoundError(f"Manifest not found: {bundle_root / MANIFEST_NAME}")
    publish_bundle(repo, bundle_root)


bundling_collection = Collection("bundle", build, clean, publish)
