"""VSL Command-Line Interface matching Master Plan Section 10."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

from . import __version__
from .adapters import export_vir_to_kine_ir
from .continuity import analyze_continuity
from .encode import encode_sequence, inspect_media, verify_av_sync
from .fonts import check_script_support
from .formatter import format_source
from .lsp import run_stdio_lsp
from .package import create_lockfile, pack_vpack
from .patch import apply_patch_text
from .presets import get_template, list_templates
from .registry import export_registry_schema
from .semantics import compile_file


def _missing_render_deps(exc: ImportError) -> int:
    print(
        f"Error: missing optional render dependency ({exc.name or exc}). "
        "Install with: pip install 'vsl-lang[render]' (or 'vsl-lang[all]').",
        file=sys.stderr,
    )
    return 2


def _build_doctor_report() -> dict:
    import importlib.util
    import shutil

    deps = {
        "Pillow": importlib.util.find_spec("PIL") is not None,
        "numpy": importlib.util.find_spec("numpy") is not None,
        "pycairo": importlib.util.find_spec("cairo") is not None,
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "ffprobe": shutil.which("ffprobe") is not None,
    }
    return {
        "vslVersion": __version__,
        "coreReady": True,
        "renderReady": deps["Pillow"] and deps["numpy"],
        "svgPathReady": deps["pycairo"],
        "videoEncodeReady": deps["ffmpeg"] and deps["ffprobe"],
        "dependencies": deps,
        "typography": check_script_support(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vsl", description="VSL — Video Styling Language Toolchain")
    parser.add_argument("--version", action="version", version=f"vsl {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # vsl init
    p_init = sub.add_parser("init", help="Initialize a new VSL project from template")
    p_init.add_argument("--template", default="vertical-promo", choices=list_templates())
    p_init.add_argument("--out", default="film.vsl")

    # vsl audit
    p_audit = sub.add_parser("audit", help="Render labeled visual audit contact sheet PNG")
    p_audit.add_argument("file", type=Path)
    p_audit.add_argument("--out", type=Path, required=True)
    p_audit.add_argument("--cols", type=int, default=4)
    p_audit.add_argument("--thumb-width", type=int, default=360)

    # vsl check
    p_check = sub.add_parser("check", help="Parse and validate a VSL file")
    p_check.add_argument("file", type=Path)
    p_check.add_argument("--strict", action="store_true", default=True)
    p_check.add_argument("--json", dest="as_json", action="store_true")

    # vsl fmt
    p_fmt = sub.add_parser("fmt", help="Format a VSL file canonically")
    p_fmt.add_argument("file", type=Path)
    p_fmt.add_argument("--write", action="store_true", help="Overwrite file in place")

    # vsl lock
    p_lock = sub.add_parser("lock", help="Generate deterministic asset lockfile")
    p_lock.add_argument("file", type=Path)

    # vsl compile
    p_comp = sub.add_parser("compile", help="Compile VSL source to Video IR (.vir)")
    p_comp.add_argument("file", type=Path)
    p_comp.add_argument("--out", type=Path, required=True)

    # vsl export-kine
    p_ek = sub.add_parser("export-kine", help="Export VSL tracks as KineIR v1 JSON (pastemedia/kine-lang)")
    p_ek.add_argument("file", type=Path)
    p_ek.add_argument("--out", type=Path, required=True)

    # vsl preview
    p_prev = sub.add_parser("preview", help="Render a single deterministic preview frame")
    p_prev.add_argument("file", type=Path)
    p_prev.add_argument("--frame", type=int, default=0)
    p_prev.add_argument("--out", type=Path, required=True)

    # vsl render
    p_rend = sub.add_parser("render", help="Render full frame sequence or encoded video")
    p_rend.add_argument("file", type=Path)
    p_rend.add_argument("--format", dest="fmt", default=None, choices=["frames", "mp4", "webm"])
    p_rend.add_argument("--out", type=Path, required=True)
    p_rend.add_argument("--no-resume", action="store_true")
    p_rend.add_argument("--target-lufs", type=float, default=None, help="Normalize mixed audio loudness to target LUFS (e.g. -16.0)")

    # vsl patch
    p_patch = sub.add_parser("patch", help="Apply a transactional .vpatch.json edit")
    p_patch.add_argument("file", type=Path)
    p_patch.add_argument("patch_file", type=Path)
    p_patch.add_argument("--dry-run", action="store_true")

    # vsl inspect
    p_insp = sub.add_parser("inspect", help="Inspect rendered media with independent ffprobe QC")
    p_insp.add_argument("media", type=Path)
    p_insp.add_argument("--expected-duration", type=float, default=None, help="Expected duration in seconds for A/V sync check")
    p_insp.add_argument("--json", dest="as_json", action="store_true")

    # vsl pack
    p_pack = sub.add_parser("pack", help="Bundle project into portable .vpack archive")
    p_pack.add_argument("file", type=Path)
    p_pack.add_argument("--out", type=Path, required=True)

    # vsl schema
    p_schema = sub.add_parser("schema", help="Export JSON Schema from VSL property registry")
    p_schema.add_argument("--out", type=Path)

    # vsl continuity
    p_cont = sub.add_parser("continuity", help="Audit persistent character continuity across scenes")
    p_cont.add_argument("file", type=Path)
    p_cont.add_argument("--json", dest="as_json", action="store_true")

    # vsl doctor
    p_doc = sub.add_parser("doctor", help="Check installed rendering, audio, and multilingual typography capabilities")
    p_doc.add_argument("--json", dest="as_json", action="store_true")

    # vsl lsp
    sub.add_parser("lsp", help="Run JSON-RPC 2.0 Language Server over stdio")

    # vsl studio
    p_studio = sub.add_parser("studio", help="Launch offline VSL Studio web IDE")
    p_studio.add_argument("--host", default="127.0.0.1")
    p_studio.add_argument("--port", type=int, default=8765)

    args = parser.parse_args(argv)

    if args.cmd == "init":
        out = Path(args.out)
        out.write_text(get_template(args.template), encoding="utf-8")
        print(f"Created {out} ({args.template})")
        return 0

    if args.cmd == "audit":
        try:
            from .audit import build_contact_sheet
        except ImportError as exc:
            return _missing_render_deps(exc)
        vir, diags = compile_file(args.file, strict=True)
        if diags.has_errors:
            for d in diags.items:
                print(d.format_human(), file=sys.stderr)
            return 1
        report = build_contact_sheet(vir, args.file.parent, args.out, cols=args.cols, thumb_width=args.thumb_width, diags=diags)
        print(json.dumps(report, indent=2))
        return 0

    if args.cmd == "check":
        vir, diags = compile_file(args.file, strict=args.strict)
        if args.as_json:
            print(json.dumps({"ok": not diags.has_errors, "diagnostics": diags.to_list(), "capabilities": vir.get("capabilities")}, indent=2))
        else:
            for d in diags.items:
                print(d.format_human())
            if not diags.has_errors:
                print(f"OK: {args.file} ({vir['project']['frameCount']} frames)")
        return 1 if diags.has_errors else 0

    if args.cmd == "fmt":
        text = args.file.read_text(encoding="utf-8")
        formatted = format_source(text, filename=str(args.file))
        if args.write:
            args.file.write_text(formatted, encoding="utf-8")
            print(f"Formatted {args.file}")
        else:
            sys.stdout.write(formatted)
        return 0

    if args.cmd == "lock":
        res = create_lockfile(args.file)
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "compile":
        vir, diags = compile_file(args.file, strict=True)
        if diags.has_errors:
            for d in diags.items:
                print(d.format_human(), file=sys.stderr)
            return 1
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(vir, indent=2), encoding="utf-8")
        print(f"Compiled VIR -> {args.out} ({vir['project']['frameCount']} frames)")
        return 0

    if args.cmd == "export-kine":
        vir, diags = compile_file(args.file, strict=True)
        if diags.has_errors:
            for d in diags.items:
                print(d.format_human(), file=sys.stderr)
            return 1
        kine_ir = export_vir_to_kine_ir(vir)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(kine_ir, indent=2), encoding="utf-8")
        print(f"Exported KineIR v1 -> {args.out} ({len(kine_ir['scenes'])} scenes, buildHash={kine_ir['buildHash'][:12]})")
        return 0

    if args.cmd == "preview":
        try:
            from .render_cpu import CpuReferenceRenderer
        except ImportError as exc:
            return _missing_render_deps(exc)
        vir, diags = compile_file(args.file, strict=True)
        if diags.has_errors:
            for d in diags.items:
                print(d.format_human(), file=sys.stderr)
            return 1
        renderer = CpuReferenceRenderer(vir, base_dir=args.file.parent, diags=diags)
        img = renderer.render_frame(args.frame)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        img.save(args.out, format="PNG")
        print(json.dumps({"frame": args.frame, "out": str(args.out), "hash": renderer.frame_hash(img)}))
        return 0

    if args.cmd == "render":
        try:
            from .audio import mix_audio_tracks
            from .render_cpu import CpuReferenceRenderer
        except ImportError as exc:
            return _missing_render_deps(exc)
        vir, diags = compile_file(args.file, strict=True)
        if diags.has_errors:
            for d in diags.items:
                print(d.format_human(), file=sys.stderr)
            return 1
        out_props = (vir.get("outputs") or [{}])[0].get("properties", {})
        fmt = args.fmt or str(out_props.get("format", "mp4"))
        if fmt not in ("frames", "mp4", "webm"):
            fmt = "mp4"
        codec = str(out_props.get("codec", "vp9" if fmt == "webm" else "h264"))
        color_profile = str(out_props.get("color", "rec709"))
        target_lufs = args.target_lufs if args.target_lufs is not None else out_props.get("target-lufs")

        renderer = CpuReferenceRenderer(vir, base_dir=args.file.parent, diags=diags)
        if fmt == "frames":
            job = renderer.render_sequence(args.out, resume=not args.no_resume)
            for d in diags.items:
                print(d.format_human(), file=sys.stderr)
            print(json.dumps({"out": str(args.out), "frameCount": job["frameCount"], "renderedNow": job["renderedNow"], "reused": job["reusedFromCache"]}))
            return 0

        with tempfile.TemporaryDirectory(prefix="vsl_render_") as tmp:
            tmp_dir = Path(tmp)
            frames_dir = tmp_dir / "frames"
            renderer.render_sequence(frames_dir, resume=False)
            wav_path = tmp_dir / "mix.wav"
            audio_info = mix_audio_tracks(vir, args.file.parent, wav_path, diags=diags, target_lufs=target_lufs)
            fps = vir["project"]["fps"]
            expected_dur = vir["project"]["frameCount"] * fps["den"] / fps["num"]
            res = encode_sequence(
                frames_dir,
                args.out,
                fps_num=fps["num"],
                fps_den=fps["den"],
                fmt=fmt,
                codec=codec,
                color_profile=color_profile,
                audio_wav=wav_path if audio_info else None,
                expected_duration_s=expected_dur,
            )
            if audio_info:
                res["audioMix"] = audio_info
            for d in diags.items:
                print(d.format_human(), file=sys.stderr)
            print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "patch":
        src = args.file.read_text(encoding="utf-8")
        patch_obj = json.loads(args.patch_file.read_text(encoding="utf-8"))
        res = apply_patch_text(src, patch_obj, base_dir=args.file.parent, dry_run=args.dry_run)
        if res["ok"] and not args.dry_run:
            args.file.write_text(res["source"], encoding="utf-8")
        out = {k: v for k, v in res.items() if k != "source"}
        print(json.dumps(out, indent=2))
        return 0 if res["ok"] else 1

    if args.cmd == "inspect":
        report = inspect_media(args.media)
        report["avSync"] = verify_av_sync(report, expected_duration_s=args.expected_duration)
        print(json.dumps(report, indent=2))
        return 0 if report["avSync"]["ok"] else 1

    if args.cmd == "pack":
        res = pack_vpack(args.file, args.out)
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "schema":
        schema = export_registry_schema()
        text = json.dumps(schema, indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8")
            print(f"Wrote registry schema -> {args.out}")
        else:
            print(text)
        return 0

    if args.cmd == "continuity":
        vir, diags = compile_file(args.file, strict=True)
        if diags.has_errors:
            for d in diags.items:
                print(d.format_human(), file=sys.stderr)
            return 1
        report = analyze_continuity(vir)
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1

    if args.cmd == "doctor":
        rep = _build_doctor_report()
        print(json.dumps(rep, indent=2))
        return 0

    if args.cmd == "lsp":
        run_stdio_lsp()
        return 0

    if args.cmd == "studio":
        try:
            from .studio_server import run_studio_server
        except ImportError as exc:
            return _missing_render_deps(exc)
        run_studio_server(host=args.host, port=args.port)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
