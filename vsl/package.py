"""Asset lockfile generator (`vsl lock`) and secure .vpack ZIP packager (`vsl pack`)."""

from __future__ import annotations

import hashlib
import json
import mimetypes
from pathlib import Path
from typing import Any, Dict, List
import zipfile

from .security import normalize_rel_path, resolve_under_root
from .semantics import compile_file


MAX_VPACK_UNCOMPRESSED_BYTES = 512 * 1024 * 1024  # 512 MiB decompression-bomb limit
MAX_VPACK_FILES = 2000
VPACK_VERSION = "0.1"


def _sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _collect_vir_fonts(vir: Dict[str, Any]) -> List[str]:
    fonts: set[str] = set()

    def walk(nodes: List[Dict[str, Any]]) -> None:
        for n in nodes:
            if n.get("kind") == "text":
                fam = n.get("properties", {}).get("font-family")
                if isinstance(fam, str) and fam.strip():
                    fonts.add(fam.strip())
            if n.get("children"):
                walk(n["children"])

    for sc in vir.get("scenes", []):
        walk(sc.get("nodes", []))
    return sorted(fonts)


def create_lockfile(vsl_path: Path) -> Dict[str, Any]:
    """Compile VSL file and write deterministic `<stem>.vsl.lock.json`."""
    vir, diags = compile_file(vsl_path, strict=True)
    if diags.has_errors:
        raise ValueError("Cannot lock VSL file with errors:\n" + "\n".join(d.format_human() for d in diags.items))

    lock = {
        "lockVersion": "0.1",
        "entry": vsl_path.name,
        "sourceHash": vir["sourceHash"],
        "remoteAccessPolicy": "deny",
        "assets": {},
    }
    for rel, info in sorted(vir.get("assets", {}).items()):
        norm_rel = normalize_rel_path(rel)
        mtype, _ = mimetypes.guess_type(norm_rel)
        lock["assets"][norm_rel] = {
            "sha256": info.get("sha256"),
            "bytes": info.get("bytes", 0),
            "mediaType": mtype or "application/octet-stream",
            "exists": info.get("exists", False),
        }

    lock_path = vsl_path.with_suffix(".vsl.lock.json")
    lock_path.write_text(json.dumps(lock, indent=2), encoding="utf-8")
    return {"lockPath": str(lock_path), "lock": lock, "vir": vir}


def pack_vpack(vsl_path: Path, out_vpack: Path) -> Dict[str, Any]:
    """Bundle VSL source, locked assets, and manifest into a portable .vpack ZIP."""
    from . import __version__

    lock_res = create_lockfile(vsl_path)
    lock = lock_res["lock"]
    vir = lock_res["vir"]
    base_dir = vsl_path.parent.resolve()

    proj = vir.get("project", {})
    out_props = (vir.get("outputs") or [{}])[0].get("properties", {})
    delivery_color = out_props.get("color", "rec709")
    if not isinstance(delivery_color, str):
        delivery_color = "rec709"
    used_features = vir.get("capabilities", {}).get("usedFeatures", ["cpu-2d"])
    req_profile = "adapter-3d" if "world-3d" in used_features else "cpu-2d"

    manifest = {
        "vpackVersion": VPACK_VERSION,
        "entry": vsl_path.name,
        "sourceHash": lock["sourceHash"],
        "remoteAccessPolicy": "deny",
        "colorProfile": {
            "working": str(proj.get("workingColor", "linear-srgb")),
            "delivery": delivery_color,
        },
        "fonts": _collect_vir_fonts(vir),
        "license": "unspecified",
        "provenance": {"tool": "vsl-lang", "toolVersion": __version__, "format": f"vpack/{VPACK_VERSION}"},
        "rendererRequirements": {
            "profile": req_profile,
            "minVslVersion": str(vir.get("vslVersion", "0.1")),
            "usedFeatures": used_features,
        },
        "assets": lock["assets"],
    }

    out_vpack.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_vpack, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        zf.writestr("vsl.lock.json", json.dumps(lock, indent=2))
        zf.write(vsl_path, arcname=vsl_path.name)

        for rel in sorted(lock["assets"].keys()):
            full = resolve_under_root(base_dir, rel)
            if not (full.exists() and full.is_file()):
                raise FileNotFoundError(f"Referenced asset missing while packing .vpack: {rel}")
            zf.write(full, arcname=rel)

    return {"vpack": str(out_vpack), "manifest": manifest}


def verify_and_unpack_vpack(vpack_path: Path, dest_dir: Path) -> Dict[str, Any]:
    """Safely verify and extract a .vpack archive, rejecting traversal, symlinks, duplicates, tampering, and zip bombs."""
    dest_dir = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(vpack_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_VPACK_FILES:
            raise ValueError(f"Too many files in .vpack ({len(infos)} > {MAX_VPACK_FILES}).")

        seen: set[str] = set()
        declared_uncompressed = 0
        normalized_map: Dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            if info.is_dir():
                continue
            name = info.filename
            # Reject symlinks (Unix mode 0120000 in external_attr upper 16 bits)
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise ValueError(f"Symlink entry rejected in .vpack: {name}")

            norm = normalize_rel_path(name)
            if norm in seen:
                raise ValueError(f"Duplicate entry in .vpack: {name}")
            seen.add(norm)
            normalized_map[norm] = info

            target = resolve_under_root(dest_dir, norm)
            _ = target

            declared_uncompressed += info.file_size
            if declared_uncompressed > MAX_VPACK_UNCOMPRESSED_BYTES:
                raise ValueError("Decompression bomb detected: declared uncompressed size exceeds limit.")

        if "manifest.json" not in seen:
            raise ValueError("Missing manifest.json in .vpack.")

        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        if manifest.get("vpackVersion") != VPACK_VERSION:
            raise ValueError(f"Unsupported vpackVersion: {manifest.get('vpackVersion')}")

        # Stream extraction with real decompressed byte tracking to defeat spoofed ZIP headers
        actual_uncompressed = 0
        for norm, info in normalized_map.items():
            target = resolve_under_root(dest_dir, norm)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    actual_uncompressed += len(chunk)
                    if actual_uncompressed > MAX_VPACK_UNCOMPRESSED_BYTES:
                        raise ValueError("Decompression bomb detected: actual uncompressed size exceeds limit.")
                    dst.write(chunk)

        # Verify entry sourceHash if recorded in manifest
        entry = manifest.get("entry")
        expected_source_hash = manifest.get("sourceHash")
        if entry and expected_source_hash:
            entry_path = resolve_under_root(dest_dir, entry)
            if not entry_path.exists():
                raise ValueError(f"Entry file missing from .vpack: {entry}")
            actual_source_hash = _sha256_bytes(entry_path.read_text(encoding="utf-8").encode("utf-8"))
            if actual_source_hash != expected_source_hash:
                raise ValueError(f"Entry sourceHash mismatch in .vpack: expected {expected_source_hash}, got {actual_source_hash}")

        # Verify SHA-256 and byte count for every locked asset in manifest
        for rel, meta in (manifest.get("assets") or {}).items():
            asset_path = resolve_under_root(dest_dir, rel)
            if not asset_path.exists():
                raise ValueError(f"Locked asset missing from .vpack: {rel}")
            if "bytes" in meta and asset_path.stat().st_size != int(meta["bytes"]):
                raise ValueError(f"Asset size mismatch for '{rel}': expected {meta['bytes']}, got {asset_path.stat().st_size}")
            if meta.get("sha256"):
                actual_hash = _sha256_file(asset_path)
                if actual_hash != meta["sha256"]:
                    raise ValueError(f"Asset SHA-256 mismatch for '{rel}': expected {meta['sha256']}, got {actual_hash}")

    return {"extractedTo": str(dest_dir), "manifest": manifest}
