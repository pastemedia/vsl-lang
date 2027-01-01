"""Persistent character continuity checker for multi-scene VSL films (Spec §5.3)."""

from __future__ import annotations

from typing import Any, Dict, List


def analyze_continuity(vir: Dict[str, Any]) -> Dict[str, Any]:
    """Audit `actor` nodes across scenes for wardrobe changes, rig mismatches, and missing snapshots.

    Per Spec §5.3:
    - A pose or position is not carried implicitly across a cut unless the scene
      references a continuity snapshot.
    - Reports contradictory identities, wardrobe changes, rig-revision mismatches,
      and missing poses to AI agents in structured JSON.
    """
    issues: List[Dict[str, Any]] = []
    registry: Dict[str, Dict[str, Any]] = {}
    appearances: Dict[str, List[Dict[str, Any]]] = {}

    for scene in vir.get("scenes", []):
        scene_id = scene["id"]
        for node in scene.get("nodes", []):
            if node.get("kind") != "actor":
                continue
            props = node.get("properties", {})
            ident = str(props.get("identity") or node["name"])
            wardrobe = str(props.get("wardrobe", ""))
            rig_rev = str(props.get("rig-revision", ""))
            voice = str(props.get("voice", ""))
            pose = str(props.get("pose", ""))
            snapshot = str(props.get("continuity", ""))

            entry = {
                "scene": scene_id,
                "node": node["id"],
                "identity": ident,
                "wardrobe": wardrobe,
                "rigRevision": rig_rev,
                "voice": voice,
                "pose": pose,
                "continuity": snapshot,
            }
            appearances.setdefault(ident, []).append(entry)

            if not pose and not snapshot:
                issues.append({
                    "code": "VSL-CONT-001",
                    "severity": "warning",
                    "identity": ident,
                    "scene": scene_id,
                    "node": node["id"],
                    "message": f"Actor '{ident}' in '{scene_id}' has neither an explicit `pose` nor a `continuity` snapshot.",
                })

            if ident not in registry:
                registry[ident] = entry
                continue

            prev = registry[ident]
            if wardrobe and prev["wardrobe"] and wardrobe != prev["wardrobe"] and not snapshot:
                issues.append({
                    "code": "VSL-CONT-002",
                    "severity": "warning",
                    "identity": ident,
                    "scene": scene_id,
                    "node": node["id"],
                    "message": f"Unannounced wardrobe change for '{ident}': '{prev['wardrobe']}' -> '{wardrobe}' without explicit continuity snapshot.",
                })
            if rig_rev and prev["rigRevision"] and rig_rev != prev["rigRevision"]:
                issues.append({
                    "code": "VSL-CONT-003",
                    "severity": "error",
                    "identity": ident,
                    "scene": scene_id,
                    "node": node["id"],
                    "message": f"Rig revision mismatch for '{ident}': '{prev['rigRevision']}' vs '{rig_rev}'.",
                })
            if voice and prev["voice"] and voice != prev["voice"]:
                issues.append({
                    "code": "VSL-CONT-004",
                    "severity": "error",
                    "identity": ident,
                    "scene": scene_id,
                    "node": node["id"],
                    "message": f"Contradictory voice reference for '{ident}': '{prev['voice']}' vs '{voice}'.",
                })

            registry[ident] = entry

    return {
        "ok": not any(i["severity"] == "error" for i in issues),
        "actorCount": len(appearances),
        "appearances": appearances,
        "issues": issues,
    }
