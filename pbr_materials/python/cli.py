"""Command-line interface for Elysium PBR Material Toolkit.

Exit codes:
- `0`: Successful analysis, packing, conversion, preparation, or Godot material build.
- `1`: Material validation failure (e.g. ambiguous competing files, invalid normal map,
       corrupted texture, or invalid manifest material rules).
- `2`: Technical, CLI argument, security/symlink/traversal, overwrite, or memory-budget error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, NoReturn

from pbr_materials.python.conventions import (
    PACKING_PRESETS,
    DiscoveryResult,
    PbrMapSlot,
    classify_texture_filename,
    discover_textures_in_directory,
)
from pbr_materials.python.io_safety import (
    MemoryBudget,
    PbrSecurityError,
    PbrToolkitError,
    PbrValidationError,
    atomic_save_png,
    atomic_write_json,
    load_image_uint8,
    prepare_safe_output_dir,
    reject_symlinks_in_chain,
    require_finite_float,
    require_int,
    resolve_contained_path,
    sanitize_identifier,
)
from pbr_materials.python.processor import (
    SUPPORTED_TARGET_RESOLUTIONS,
    convert_normal_map_handedness,
    extract_channel_from_image,
    invert_glossiness_to_roughness,
    pack_channels_to_image,
    prepare_material_set,
)
from pbr_materials.python.provenance import AssetProvenance, build_provenance_record
from pbr_materials.python.report import (
    build_pbr_report,
    format_pbr_console_summary,
    write_pbr_reports,
)
from pbr_materials.python.runner import (
    DEFAULT_PBR_GODOT_PROJECT,
    run_godot_material_build,
)
from pbr_materials.python.validator import analyze_material_inputs
from pbr_materials.python.vram_estimator import (
    estimate_material_memory,
    estimate_texture_memory,
)

EXIT_OK: int = 0
EXIT_VALIDATION_FAILED: int = 1
EXIT_TECHNICAL_ERROR: int = 2


class SafePbrArgumentParser(argparse.ArgumentParser):
    """ArgumentParser guaranteed to return exit code 2 on invalid CLI arguments."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"CLI ERROR: {message}\n")
        raise SystemExit(EXIT_TECHNICAL_ERROR)


def _parse_slot_assignment(raw: str) -> tuple[PbrMapSlot, str]:
    if "=" not in raw:
        raise argparse.ArgumentTypeError(
            f"Invalid --map '{raw}'; expected '<slot>=<relative_path>'."
        )
    slot_raw, rel_path = raw.split("=", 1)
    try:
        slot = PbrMapSlot(slot_raw.strip().lower())
    except ValueError as exc:
        valid = ", ".join(s.value for s in PbrMapSlot)
        raise argparse.ArgumentTypeError(
            f"Unknown PBR slot '{slot_raw}'. Valid slots: {valid}"
        ) from exc
    return slot, rel_path.strip()


def _load_json_object(path: Path, label: str) -> dict[str, Any]:
    reject_symlinks_in_chain(path)
    if not path.is_file():
        raise PbrValidationError("missing_file", f"{label} not found: '{path.name}'.")
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PbrValidationError(
            "invalid_json", f"Invalid {label} JSON: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise PbrValidationError("invalid_json", f"{label} root must be a JSON object.")
    return parsed


def _validate_material_parameters(params: dict[str, Any]) -> dict[str, Any]:
    """Validate optional scalar/UV/transparency material parameters with strict finiteness."""
    out: dict[str, Any] = {}
    if "albedo_color" in params:
        col = params["albedo_color"]
        if not isinstance(col, list) or len(col) not in (3, 4):
            raise PbrValidationError(
                "invalid_parameter",
                "'albedo_color' must be a 3- or 4-element [0..1] list.",
            )
        rgba = [require_finite_float(v, "albedo_color", 0.0, 1.0) for v in col]
        if len(rgba) == 3:
            rgba.append(1.0)
        out["albedo_color"] = rgba

    for key, lo, hi in (
        ("metallic", 0.0, 1.0),
        ("roughness", 0.0, 1.0),
        ("normal_scale", -8.0, 8.0),
        ("ao_light_affect", 0.0, 1.0),
        ("emission_energy", 0.0, 64.0),
        ("heightmap_scale", -20.0, 20.0),
        ("alpha_scissor_threshold", 0.0, 1.0),
    ):
        if key in params and params[key] is not None:
            out[key] = require_finite_float(params[key], key, lo, hi)

    if "uv1_scale" in params and params["uv1_scale"] is not None:
        uv = params["uv1_scale"]
        if not isinstance(uv, list) or len(uv) != 3:
            raise PbrValidationError(
                "invalid_parameter", "'uv1_scale' must be a 3-element [x, y, z] list."
            )
        out["uv1_scale"] = [
            require_finite_float(v, "uv1_scale", -1024.0, 1024.0) for v in uv
        ]

    if "texture_repeat" in params and params["texture_repeat"] is not None:
        if not isinstance(params["texture_repeat"], bool):
            raise PbrValidationError(
                "invalid_parameter", "'texture_repeat' must be a boolean."
            )
        out["texture_repeat"] = params["texture_repeat"]

    if "transparency_mode" in params and params["transparency_mode"] is not None:
        tmode = str(params["transparency_mode"]).strip().lower()
        if tmode not in ("disabled", "alpha", "alpha_scissor", "alpha_hash"):
            raise PbrValidationError(
                "invalid_parameter",
                f"Unsupported transparency_mode '{tmode}'; expected disabled|alpha|alpha_scissor|alpha_hash.",
            )
        out["transparency_mode"] = tmode

    return out


def _resolve_inputs_from_args(
    args: argparse.Namespace,
) -> tuple[
    str,
    Path,
    dict[PbrMapSlot, Path],
    dict[PbrMapSlot, str | None],
    DiscoveryResult | None,
    AssetProvenance,
    dict[str, Any],
]:
    """Resolve material name, base directory, slot map, normal conventions, provenance, and params."""
    normal_conventions: dict[PbrMapSlot, str | None] = {}
    discovery: DiscoveryResult | None = None
    mat_params: dict[str, Any] = {}

    if getattr(args, "manifest", None) is not None:
        manifest_path: Path = args.manifest
        raw = _load_json_object(manifest_path, "material manifest")
        base_dir = manifest_path.parent
        if raw.get("texture_dir"):
            base_dir = resolve_contained_path(
                manifest_path.parent, str(raw["texture_dir"]), must_exist=False
            )
            if not base_dir.is_dir():
                raise PbrValidationError(
                    "missing_directory",
                    f"Manifest texture_dir not found: '{base_dir.name}'.",
                )

        mat_name = sanitize_identifier(
            str(
                getattr(args, "material_name", None)
                or raw.get("material_name", "material")
            ),
            "material_name",
        )
        raw_maps = raw.get("textures")
        if not isinstance(raw_maps, dict) or not raw_maps:
            raise PbrValidationError(
                "invalid_manifest", "Manifest requires a non-empty 'textures' object."
            )

        slot_paths: dict[PbrMapSlot, Path] = {}
        seen_slots: set[PbrMapSlot] = set()
        for slot_str, rel_file in raw_maps.items():
            try:
                slot = PbrMapSlot(str(slot_str).strip().lower())
            except ValueError as exc:
                raise PbrValidationError(
                    "invalid_manifest",
                    f"Unknown texture slot '{slot_str}' in manifest.",
                ) from exc
            if slot in seen_slots:
                raise PbrValidationError(
                    "duplicate_slot", f"Duplicate slot '{slot.value}'."
                )
            seen_slots.add(slot)
            p = resolve_contained_path(base_dir, str(rel_file), must_exist=True)
            slot_paths[slot] = p
            _, n_conv, _, _ = classify_texture_filename(p.name)
            normal_conventions[slot] = n_conv

        if raw.get("normal_convention"):
            nc = str(raw["normal_convention"]).strip().lower()
            if nc not in ("opengl", "directx", "unknown"):
                raise PbrValidationError(
                    "invalid_manifest", f"Invalid normal_convention '{nc}' in manifest."
                )
            normal_conventions[PbrMapSlot.NORMAL] = nc

        prov = AssetProvenance.from_dict(
            raw.get("provenance", {})
            if isinstance(raw.get("provenance"), dict)
            else {},
            default_name=mat_name,
        )
        if isinstance(raw.get("parameters"), dict):
            mat_params = _validate_material_parameters(raw["parameters"])
    else:
        if getattr(args, "input_dir", None) is None:
            raise PbrValidationError(
                "missing_argument", "Specify either --input-dir or --manifest."
            )
        base_dir = args.input_dir
        reject_symlinks_in_chain(base_dir)
        discovery = discover_textures_in_directory(
            base_dir, material_prefix=getattr(args, "prefix", None)
        )
        mat_name = sanitize_identifier(
            str(getattr(args, "material_name", None) or discovery.material_prefix),
            "material_name",
        )
        slot_paths = {}
        for slot, dtex in discovery.assigned.items():
            slot_paths[slot] = resolve_contained_path(
                base_dir, dtex.filename, must_exist=True
            )
            normal_conventions[slot] = dtex.normal_convention

        prov = AssetProvenance(
            asset_name=mat_name,
            author=str(getattr(args, "author", "") or ""),
            source_name=str(getattr(args, "source_name", "") or ""),
            download_url=str(getattr(args, "download_url", "") or ""),
            license_id=str(getattr(args, "license_id", "") or ""),
            license_url=str(getattr(args, "license_url", "") or ""),
        )

    # Apply explicit CLI `--map slot=rel_path` overrides (resolving any ambiguity for that slot)
    manual_maps: list[tuple[PbrMapSlot, str]] = getattr(args, "manual_maps", None) or []
    overridden_slots: set[PbrMapSlot] = set()
    for slot, rel_path in manual_maps:
        if slot in overridden_slots:
            raise PbrValidationError(
                "duplicate_slot", f"Duplicate --map override for slot '{slot.value}'."
            )
        overridden_slots.add(slot)
        p = resolve_contained_path(base_dir, rel_path, must_exist=True)
        slot_paths[slot] = p
        _, n_conv, _, _ = classify_texture_filename(p.name)
        normal_conventions[slot] = n_conv
        if discovery is not None and slot in discovery.ambiguous:
            rem_amb = {k: v for k, v in discovery.ambiguous.items() if k != slot}
            discovery = DiscoveryResult(
                material_prefix=discovery.material_prefix,
                assigned=discovery.assigned,
                ambiguous=rem_amb,
                unmatched_files=discovery.unmatched_files,
                competing_models=discovery.competing_models,
            )

    if getattr(args, "normal_convention", None):
        normal_conventions[PbrMapSlot.NORMAL] = (
            str(args.normal_convention).strip().lower()
        )

    return (
        mat_name,
        base_dir,
        slot_paths,
        normal_conventions,
        discovery,
        prov,
        mat_params,
    )


def _budget_from_args(args: argparse.Namespace) -> MemoryBudget:
    max_mp = getattr(args, "max_megapixels", None)
    max_px = (
        round(require_finite_float(max_mp, "max_megapixels", 0.1, 256.0) * 1_000_000)
        if max_mp is not None
        else 16_777_216
    )
    return MemoryBudget(max_pixels_per_image=max_px)


def _cmd_analyze(args: argparse.Namespace) -> int:
    budget = _budget_from_args(args)
    mat_name, base_dir, slot_paths, norm_convs, discovery, prov, _ = (
        _resolve_inputs_from_args(args)
    )
    analysis = analyze_material_inputs(
        material_name=mat_name,
        slot_paths=slot_paths,
        normal_conventions=norm_convs,
        discovery=discovery,
        budget=budget,
    )
    prov_dict = build_provenance_record(prov, [], [], [])
    report = build_pbr_report(
        title="PBR Material Analysis Report",
        material_name=mat_name,
        analysis_dict=analysis.to_dict(),
        provenance_dict=prov_dict,
    )
    if args.output is not None:
        out_dir = prepare_safe_output_dir(
            args.output, source_dirs=[base_dir], overwrite=args.overwrite_output
        )
        write_pbr_reports(report, out_dir, write_html=not args.no_html)
    print(format_pbr_console_summary(report))
    return EXIT_OK if analysis.valid else EXIT_VALIDATION_FAILED


def _cmd_pack_orm(args: argparse.Namespace) -> int:
    budget = _budget_from_args(args)
    src_dirs: list[Path] = []
    ao_arr = None
    rough_arr = None
    metal_arr = None

    if args.ao is not None:
        ao_arr, _ = load_image_uint8(args.ao, budget=budget)
        src_dirs.append(args.ao.parent)
    if args.roughness is not None and args.glossiness is not None:
        raise PbrValidationError(
            "competing_inputs", "Specify either --roughness or --glossiness, not both."
        )
    if args.roughness is not None:
        rough_arr, _ = load_image_uint8(args.roughness, budget=budget)
        src_dirs.append(args.roughness.parent)
    elif args.glossiness is not None:
        gloss_raw, _ = load_image_uint8(args.glossiness, budget=budget)
        rough_arr = invert_glossiness_to_roughness(gloss_raw)
        src_dirs.append(args.glossiness.parent)
    if args.metallic is not None:
        metal_arr, _ = load_image_uint8(args.metallic, budget=budget)
        src_dirs.append(args.metallic.parent)

    out_dir = prepare_safe_output_dir(
        args.output, source_dirs=src_dirs, overwrite=args.overwrite_output
    )
    packed, notes = pack_channels_to_image(
        ao=ao_arr,
        roughness=rough_arr,
        metallic=metal_arr,
        preset=args.preset,
    )
    if args.glossiness is not None:
        notes.insert(0, "Inverted glossiness input to roughness (255 - gloss).")

    out_name = f"{sanitize_identifier(args.name, 'name')}_{args.preset.lower()}.png"
    out_png = out_dir / out_name
    atomic_save_png(out_png, packed)
    atomic_write_json(
        out_dir / "pack_report.json",
        {
            "schema_version": 1,
            "output_file": out_name,
            "preset": args.preset.lower(),
            "width": int(packed.shape[1]),
            "height": int(packed.shape[0]),
            "notes": notes,
        },
    )
    print(
        f"Packed '{out_name}' ({packed.shape[1]}x{packed.shape[0]}): "
        + "; ".join(notes)
    )
    return EXIT_OK


def _cmd_extract_channel(args: argparse.Namespace) -> int:
    budget = _budget_from_args(args)
    arr, _ = load_image_uint8(args.input, budget=budget)
    out_dir = prepare_safe_output_dir(
        args.output, source_dirs=[args.input.parent], overwrite=args.overwrite_output
    )
    plane = extract_channel_from_image(arr, channel=args.channel, preset=args.preset)
    safe_ch = sanitize_identifier(args.channel, "channel")
    out_png = out_dir / f"{sanitize_identifier(args.name, 'name')}_{safe_ch}.png"
    atomic_save_png(out_png, plane)
    print(
        f"Extracted channel '{args.channel}' -> {out_png.name} ({plane.shape[1]}x{plane.shape[0]})"
    )
    return EXIT_OK


def _cmd_convert_normal(args: argparse.Namespace) -> int:
    budget = _budget_from_args(args)
    arr, _ = load_image_uint8(args.input, budget=budget)
    out_dir = prepare_safe_output_dir(
        args.output, source_dirs=[args.input.parent], overwrite=args.overwrite_output
    )
    conv_arr, note = convert_normal_map_handedness(
        arr,
        source_convention=args.source_convention,
        target_convention=args.target_convention,
        renormalize=args.renormalize,
        chunk_rows=budget.chunk_rows,
    )
    suffix = "nor_gl" if args.target_convention == "opengl" else "nor_dx"
    out_png = out_dir / f"{sanitize_identifier(args.name, 'name')}_{suffix}.png"
    atomic_save_png(out_png, conv_arr)
    atomic_write_json(
        out_dir / "normal_conversion_report.json",
        {
            "schema_version": 1,
            "output_file": out_png.name,
            "source_convention": args.source_convention,
            "target_convention": args.target_convention,
            "renormalized": bool(args.renormalize),
            "note": note,
        },
    )
    print(f"{out_png.name}: {note}")
    return EXIT_OK


def _cmd_prepare(args: argparse.Namespace) -> int:
    budget = _budget_from_args(args)
    mat_name, base_dir, slot_paths, norm_convs, discovery, prov, mat_params = (
        _resolve_inputs_from_args(args)
    )
    analysis = analyze_material_inputs(
        material_name=mat_name,
        slot_paths=slot_paths,
        normal_conventions=norm_convs,
        discovery=discovery,
        budget=budget,
    )
    if not analysis.valid:
        report = build_pbr_report(
            title="PBR Material Preparation (Aborted: Validation Failed)",
            material_name=mat_name,
            analysis_dict=analysis.to_dict(),
        )
        print(format_pbr_console_summary(report))
        return EXIT_VALIDATION_FAILED

    prep = prepare_material_set(
        material_name=mat_name,
        slot_paths=slot_paths,
        output_dir=args.output,
        source_dirs=[base_dir],
        normal_convention=norm_convs.get(PbrMapSlot.NORMAL),
        target_resolution=args.target_resolution,
        allow_upscale=args.allow_upscale,
        pack_orm=not args.no_pack_orm,
        overwrite=args.overwrite_output,
        budget=budget,
        scalar_parameters={
            k: float(mat_params[k])
            for k in ("metallic", "roughness")
            if k in mat_params
        },
    )
    out_resolved = args.output.resolve()

    material_spec = {
        "schema_version": 1,
        "material_name": mat_name,
        "material_type": prep["material_type"],
        "has_transparency": prep["has_transparency"],
        "textures": prep["textures"],
        "parameters": mat_params,
    }
    atomic_write_json(out_resolved / "material_spec.json", material_spec)

    prov_dict = build_provenance_record(
        provenance=prov,
        source_files=prep["input_files"],
        transformations=prep["transformations"],
        generated_files=prep["generated_files"],
    )
    atomic_write_json(out_resolved / "provenance.json", prov_dict)

    godot_build_dict: dict[str, Any] | None = None
    if args.godot:
        godot_build_dict = run_godot_material_build(
            godot_bin=args.godot,
            prepared_dir=out_resolved,
            material_spec=material_spec,
            output_dir=out_resolved,
            render_preview=args.render_preview,
            renderer=args.renderer,
            use_xvfb=args.xvfb,
            res_prefix_override=args.godot_res_prefix,
            godot_project_dir=args.godot_project,
            timeout_sec=args.timeout,
        )

    report = build_pbr_report(
        title="PBR Material Preparation Report",
        material_name=mat_name,
        analysis_dict=analysis.to_dict(),
        preparation_dict=prep,
        provenance_dict=prov_dict,
        godot_build_dict=godot_build_dict,
    )
    write_pbr_reports(report, out_resolved, write_html=not args.no_html)
    print(format_pbr_console_summary(report))
    return EXIT_OK


def _cmd_build_godot(args: argparse.Namespace) -> int:
    spec_path = resolve_contained_path(
        args.prepared_dir, "material_spec.json", must_exist=True
    )
    spec = _load_json_object(spec_path, "material_spec.json")
    if "parameters" in spec and isinstance(spec["parameters"], dict):
        spec["parameters"] = _validate_material_parameters(spec["parameters"])

    out_dir = (
        prepare_safe_output_dir(
            args.output,
            source_dirs=[args.prepared_dir],
            overwrite=args.overwrite_output,
        )
        if args.output is not None
        else args.prepared_dir.resolve()
    )
    res = run_godot_material_build(
        godot_bin=args.godot,
        prepared_dir=args.prepared_dir.resolve(),
        material_spec=spec,
        output_dir=out_dir,
        render_preview=args.render_preview,
        renderer=args.renderer,
        use_xvfb=args.xvfb,
        res_prefix_override=args.godot_res_prefix,
        godot_project_dir=args.godot_project,
        timeout_sec=args.timeout,
    )
    print(
        f"Built {res['tres_file']} ({res['material_class']}, "
        f"reload_verified={res['tres_reload_verified']}, previews={len(res['previews'])})"
    )
    return EXIT_OK


def _cmd_validate_manifest(args: argparse.Namespace) -> int:
    budget = _budget_from_args(args)
    mat_name, _, slot_paths, norm_convs, discovery, prov, _ = _resolve_inputs_from_args(
        args
    )
    analysis = analyze_material_inputs(
        material_name=mat_name,
        slot_paths=slot_paths,
        normal_conventions=norm_convs,
        discovery=discovery,
        budget=budget,
    )
    prov_dict = build_provenance_record(prov, [], [], [])
    payload = {
        "schema_version": 1,
        "material_name": mat_name,
        "valid": analysis.valid,
        "license_status": prov_dict["license_status"],
        "provenance_warnings": prov_dict["provenance_warnings"],
        "analysis": analysis.to_dict(),
    }
    if args.json_output is not None:
        reject_symlinks_in_chain(args.json_output.parent)
        atomic_write_json(args.json_output, payload)
    print(
        f"Manifest '{mat_name}': valid={analysis.valid}, "
        f"errors={analysis.error_count}, warnings={analysis.warning_count}, "
        f"license_status={prov_dict['license_status']}"
    )
    if args.require_license and prov_dict["license_status"] != "declared":
        return EXIT_VALIDATION_FAILED
    return EXIT_OK if analysis.valid else EXIT_VALIDATION_FAILED


def _cmd_estimate_memory(args: argparse.Namespace) -> int:
    if args.width is not None or args.height is not None:
        if args.width is None or args.height is None:
            raise PbrValidationError(
                "missing_argument",
                "Both --width and --height are required for direct estimation.",
            )
        slot = PbrMapSlot(args.slot)
        single = estimate_texture_memory(
            width=require_int(args.width, "width", 1, 16384),
            height=require_int(args.height, "height", 1, 16384),
            channels=require_int(args.channels, "channels", 1, 4),
            slot=slot,
            has_alpha=args.channels == 4,
            include_mipmaps=not args.no_mipmaps,
        )
        if args.json_output is not None:
            atomic_write_json(args.json_output, single)
        print(json.dumps(single, indent=2, allow_nan=False))
        return EXIT_OK

    budget = _budget_from_args(args)
    mat_name, _, slot_paths, norm_convs, discovery, _, _ = _resolve_inputs_from_args(
        args
    )
    analysis = analyze_material_inputs(
        material_name=mat_name,
        slot_paths=slot_paths,
        normal_conventions=norm_convs,
        discovery=discovery,
        budget=budget,
    )
    summary = estimate_material_memory(
        [t["memory_estimate"] for t in analysis.textures.values()]
    )
    if args.json_output is not None:
        atomic_write_json(args.json_output, summary)
    print(json.dumps(summary, indent=2, allow_nan=False))
    return EXIT_OK if analysis.valid else EXIT_VALIDATION_FAILED


def _add_discovery_and_prov_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--input-dir", type=Path, help="Directory of source PBR textures"
    )
    parser.add_argument("--manifest", type=Path, help="Explicit material JSON manifest")
    parser.add_argument("--material-name", help="Override material identifier")
    parser.add_argument(
        "--prefix", help="Filter directory discovery to filename stem prefix"
    )
    parser.add_argument(
        "--map",
        action="append",
        dest="manual_maps",
        type=_parse_slot_assignment,
        help="Explicit slot override '<slot>=<relative_path>' (repeatable)",
    )
    parser.add_argument(
        "--normal-convention",
        choices=("opengl", "directx"),
        help="Explicit source normal-map green-channel convention",
    )
    parser.add_argument(
        "--max-megapixels", type=float, help="Per-image megapixel cap (default 16.77)"
    )
    parser.add_argument("--author", help="Upstream asset author/creator")
    parser.add_argument("--source-name", help="Upstream repository or asset pack name")
    parser.add_argument("--download-url", help="Upstream asset URL")
    parser.add_argument(
        "--license-id", help="SPDX license identifier (e.g. CC0-1.0, CC-BY-4.0)"
    )
    parser.add_argument("--license-url", help="License deed/text URL")


def build_parser() -> SafePbrArgumentParser:
    parser = SafePbrArgumentParser(
        prog="pbr_materials",
        description="Elysium Godot Toolkit — Standalone PBR Material Toolkit CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. analyze
    p_an = sub.add_parser(
        "analyze", help="Analyze and validate PBR textures, color spaces, and VRAM"
    )
    _add_discovery_and_prov_args(p_an)
    p_an.add_argument(
        "--output", type=Path, help="Optional separate report output directory"
    )
    p_an.add_argument("--overwrite-output", action="store_true")
    p_an.add_argument("--no-html", action="store_true")

    # 2. pack-orm
    p_pk = sub.add_parser(
        "pack-orm", help="Pack AO, Roughness/Glossiness, and Metallic maps"
    )
    p_pk.add_argument("--name", default="material", help="Output filename stem")
    p_pk.add_argument("--ao", type=Path, help="Ambient Occlusion texture path")
    p_pk.add_argument("--roughness", type=Path, help="Roughness texture path")
    p_pk.add_argument(
        "--glossiness",
        type=Path,
        help="Glossiness texture path (inverted to roughness)",
    )
    p_pk.add_argument("--metallic", type=Path, help="Metallic texture path")
    p_pk.add_argument("--preset", choices=tuple(sorted(PACKING_PRESETS)), default="orm")
    p_pk.add_argument("--max-megapixels", type=float)
    p_pk.add_argument(
        "--output", type=Path, required=True, help="Separate output directory"
    )
    p_pk.add_argument("--overwrite-output", action="store_true")

    # 3. extract-channel
    p_ex = sub.add_parser(
        "extract-channel", help="Extract a single channel from a packed texture"
    )
    p_ex.add_argument("--input", type=Path, required=True)
    p_ex.add_argument(
        "--channel",
        required=True,
        help="r|g|b|a or ao|roughness|metallic (with --preset)",
    )
    p_ex.add_argument("--preset", choices=tuple(sorted(PACKING_PRESETS)))
    p_ex.add_argument("--name", default="extracted")
    p_ex.add_argument("--max-megapixels", type=float)
    p_ex.add_argument("--output", type=Path, required=True)
    p_ex.add_argument("--overwrite-output", action="store_true")

    # 4. convert-normal
    p_cn = sub.add_parser(
        "convert-normal", help="Explicitly convert DirectX <-> OpenGL normal maps"
    )
    p_cn.add_argument("--input", type=Path, required=True)
    p_cn.add_argument(
        "--source-convention", choices=("directx", "opengl"), required=True
    )
    p_cn.add_argument(
        "--target-convention", choices=("opengl", "directx"), default="opengl"
    )
    p_cn.add_argument(
        "--renormalize",
        action="store_true",
        help="Renormalize XYZ vectors to unit length",
    )
    p_cn.add_argument("--name", default="material")
    p_cn.add_argument("--max-megapixels", type=float)
    p_cn.add_argument("--output", type=Path, required=True)
    p_cn.add_argument("--overwrite-output", action="store_true")

    # 5. prepare
    p_pr = sub.add_parser(
        "prepare",
        help="Validate, pack ORM, convert normals/sRGB, record provenance, and optionally build .tres",
    )
    _add_discovery_and_prov_args(p_pr)
    p_pr.add_argument(
        "--target-resolution",
        type=int,
        choices=tuple(sorted(SUPPORTED_TARGET_RESOLUTIONS)),
        help="Target texture size (512, 1024, 2048, 4096)",
    )
    p_pr.add_argument(
        "--allow-upscale", action="store_true", help="Explicitly authorize upscaling"
    )
    p_pr.add_argument(
        "--no-pack-orm", action="store_true", help="Keep AO/Roughness/Metallic separate"
    )
    p_pr.add_argument(
        "--godot", help="Optional Godot 4 binary to build & verify .tres material"
    )
    p_pr.add_argument("--godot-project", type=Path, default=DEFAULT_PBR_GODOT_PROJECT)
    p_pr.add_argument(
        "--godot-res-prefix", help="Target res:// prefix written into .tres"
    )
    p_pr.add_argument(
        "--render-preview",
        action="store_true",
        help="Render sphere/cube/plane preview PNGs",
    )
    p_pr.add_argument(
        "--renderer",
        choices=("gl_compatibility", "forward_plus", "mobile"),
        default="gl_compatibility",
    )
    p_pr.add_argument("--xvfb", action="store_true")
    p_pr.add_argument("--timeout", type=int, default=120)
    p_pr.add_argument("--no-html", action="store_true")
    p_pr.add_argument(
        "--output", type=Path, required=True, help="Disjoint output directory"
    )
    p_pr.add_argument("--overwrite-output", action="store_true")

    # 6. build-godot
    p_bg = sub.add_parser(
        "build-godot", help="Build and verify Godot .tres from a prepared directory"
    )
    p_bg.add_argument("--prepared-dir", type=Path, required=True)
    p_bg.add_argument("--godot", required=True)
    p_bg.add_argument("--godot-project", type=Path, default=DEFAULT_PBR_GODOT_PROJECT)
    p_bg.add_argument(
        "--godot-res-prefix", help="Target res:// prefix written into .tres"
    )
    p_bg.add_argument("--render-preview", action="store_true")
    p_bg.add_argument(
        "--renderer",
        choices=("gl_compatibility", "forward_plus", "mobile"),
        default="gl_compatibility",
    )
    p_bg.add_argument("--xvfb", action="store_true")
    p_bg.add_argument("--timeout", type=int, default=120)
    p_bg.add_argument(
        "--output", type=Path, help="Optional separate output dir for .tres/previews"
    )
    p_bg.add_argument("--overwrite-output", action="store_true")

    # 7. validate-manifest
    p_vm = sub.add_parser(
        "validate-manifest", help="Validate a PBR material JSON manifest"
    )
    p_vm.add_argument("--manifest", type=Path, required=True)
    p_vm.add_argument(
        "--require-license",
        action="store_true",
        help="Fail if license is missing/unknown",
    )
    p_vm.add_argument("--max-megapixels", type=float)
    p_vm.add_argument("--json-output", type=Path)

    # 8. estimate-memory
    p_em = sub.add_parser(
        "estimate-memory", help="Estimate uncompressed, mipmap, and GPU VRAM usage"
    )
    _add_discovery_and_prov_args(p_em)
    p_em.add_argument(
        "--width", type=int, help="Direct width for single-texture formula"
    )
    p_em.add_argument(
        "--height", type=int, help="Direct height for single-texture formula"
    )
    p_em.add_argument("--channels", type=int, default=4)
    p_em.add_argument(
        "--slot", choices=tuple(s.value for s in PbrMapSlot), default="albedo"
    )
    p_em.add_argument("--no-mipmaps", action="store_true")
    p_em.add_argument("--json-output", type=Path)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "analyze": _cmd_analyze,
        "pack-orm": _cmd_pack_orm,
        "extract-channel": _cmd_extract_channel,
        "convert-normal": _cmd_convert_normal,
        "prepare": _cmd_prepare,
        "build-godot": _cmd_build_godot,
        "validate-manifest": _cmd_validate_manifest,
        "estimate-memory": _cmd_estimate_memory,
    }
    try:
        return dispatch[args.command](args)
    except (PbrSecurityError, PbrValidationError, PbrToolkitError) as exc:
        sys.stderr.write(f"PBR ERROR [{exc.code}]: {exc.message}\n")
        return EXIT_TECHNICAL_ERROR


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
