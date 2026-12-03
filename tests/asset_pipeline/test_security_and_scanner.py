"""Security, untrusted-input bounds, sanitization, and incremental scanner tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from PIL import Image

from asset_pipeline.python.reporting import (
    render_findings_csv,
    render_inventory_csv,
    render_offline_html_report,
)
from asset_pipeline.python.safety import (
    AssetLimitError,
    AssetPipelineError,
    AssetSecurityError,
    AuditLimits,
    dumps_strict_json,
    parse_safe_svg_metadata,
    prepare_safe_output_dir,
    prepare_safe_output_file,
    require_finite_float,
    require_int,
    resolve_contained_path,
    sanitize_csv_cell,
)
from asset_pipeline.python.scanner import ScanOptions, scan_asset_directory
from asset_pipeline.python.texture_and_import import inspect_texture_or_svg


def test_numeric_and_boolean_guards() -> None:
    assert require_int(42, "x", 0, 100) == 42
    with pytest.raises(AssetPipelineError):
        require_int(True, "x")
    with pytest.raises(AssetPipelineError):
        require_int(3.14, "x")
    with pytest.raises(AssetPipelineError):
        require_int(-1, "x", 0, 10)

    assert require_finite_float(1.5, "f", 0.0, 2.0) == 1.5
    for bad in (False, float("nan"), float("inf"), float("-inf"), "1.0"):
        with pytest.raises(AssetPipelineError):
            require_finite_float(bad, "f")

    with pytest.raises(AssetPipelineError):
        dumps_strict_json({"bad": float("nan")})


def test_path_traversal_null_byte_and_symlink_rejection(tmp_path: Path) -> None:
    scan_root = tmp_path / "project"
    scan_root.mkdir()
    secret = tmp_path / "outside.txt"
    secret.write_text("secret", encoding="utf-8")

    with pytest.raises(AssetSecurityError):
        resolve_contained_path(scan_root, "../outside.txt")
    with pytest.raises(AssetSecurityError):
        resolve_contained_path(scan_root, "/etc/passwd")
    with pytest.raises(AssetSecurityError):
        resolve_contained_path(scan_root, "sub\x00bad.png")

    link_path = scan_root / "evil_link.png"
    os.symlink(secret, link_path)
    with pytest.raises(AssetSecurityError):
        scan_asset_directory(scan_root)


def test_output_overlap_and_overwrite_protection(tmp_path: Path) -> None:
    scan_root = tmp_path / "assets"
    scan_root.mkdir()
    (scan_root / "a.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8"
    )

    # Output inside scan_root is strictly prohibited
    with pytest.raises(AssetSecurityError):
        prepare_safe_output_dir(
            scan_root / "reports", scan_roots=[scan_root], overwrite=True
        )
    with pytest.raises(AssetSecurityError):
        prepare_safe_output_file(
            scan_root / "out.json", scan_roots=[scan_root], overwrite=True
        )

    # Non-empty output dir without overwrite=True is rejected
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "existing.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(AssetSecurityError):
        prepare_safe_output_dir(out_dir, scan_roots=[scan_root], overwrite=False)
    assert (
        prepare_safe_output_dir(out_dir, scan_roots=[scan_root], overwrite=True)
        == out_dir.resolve()
    )


def test_csv_formula_and_html_xss_sanitization() -> None:
    for payload in (
        "=CMD|' /C calc'!A0",
        "+SUM(A1:A2)",
        "-2+3",
        "@IMPORTXML()",
        "\tcmd",
        "\ncmd",
    ):
        sanitized = sanitize_csv_cell(payload)
        assert sanitized.startswith("'")

    fake_report = {
        "schema_version": "1.0.0",
        "toolkit_version": "0.1.0",
        "summary": {
            "passed": False,
            "total_files": 1,
            "error_count": 1,
            "warning_count": 0,
            "info_count": 0,
        },
        "budget_policy": {"profile_name": "balanced", "disclaimer": "Safe"},
        "dependencies": {"edge_count": 0, "cycles": [], "potential_orphans": []},
        "provenance": {
            "legal_disclaimer": "Safe",
            "documented_asset_count": 0,
            "tracked_asset_count": 1,
        },
        "assets": [
            {
                "relative_path": "=evil/<img src=x onerror=alert(1)>.png",
                "category": "texture",
                "extension": ".png",
                "supported": True,
                "size_bytes": 128,
                "sha256": "a" * 64,
                "findings": [
                    {
                        "severity": "error",
                        "code": "bad",
                        "message": "<script>alert(1)</script>",
                    }
                ],
            }
        ],
        "findings": [
            {
                "severity": "error",
                "category": "security",
                "code": "xss_attempt",
                "asset_path": "=evil/<script>alert(1)</script>.png",
                "message": 'Injected "<script>evil()</script>" & =HYPERLINK()',
            }
        ],
    }
    inv_csv = render_inventory_csv(fake_report)
    fnd_csv = render_findings_csv(fake_report)
    html_doc = render_offline_html_report(fake_report)

    assert "'=evil/" in inv_csv
    assert "'=evil/" in fnd_csv
    assert "<script>evil()</script>" not in html_doc
    assert "&lt;script&gt;evil()&lt;/script&gt;" in html_doc
    assert "Content-Security-Policy" in html_doc


def test_svg_xxe_script_and_element_bounds(tmp_path: Path) -> None:
    xxe_svg = tmp_path / "xxe.svg"
    xxe_svg.write_text(
        '<?xml version="1.0"?>\n<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>\n'
        '<svg xmlns="http://www.w3.org/2000/svg">&xxe;</svg>',
        encoding="utf-8",
    )
    with pytest.raises(AssetSecurityError):
        parse_safe_svg_metadata(xxe_svg, AuditLimits())

    many_svg = tmp_path / "many.svg"
    rects = "".join("<rect width='1' height='1'/>" for _ in range(30))
    many_svg.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 16">{rects}<script>x()</script></svg>',
        encoding="utf-8",
    )
    with pytest.raises(AssetLimitError):
        parse_safe_svg_metadata(many_svg, AuditLimits(max_svg_elements=20))

    res = inspect_texture_or_svg(many_svg, limits=AuditLimits(max_svg_elements=100))
    assert res["width"] == 32.0
    assert res["height"] == 16.0
    assert any(f["code"] == "svg_embedded_script_prohibited" for f in res["findings"])


def test_scanner_limits_determinism_duplicates_and_incremental_cache(
    tmp_path: Path,
) -> None:
    root = tmp_path / "lib"
    (root / "sub").mkdir(parents=True)
    img_p1 = root / "b_tex.png"
    img_p2 = root / "sub" / "a_tex_dup.png"
    Image.new("RGBA", (16, 16), (10, 20, 30, 255)).save(img_p1, format="PNG")
    img_p2.write_bytes(img_p1.read_bytes())
    (root / "unknown.fbx").write_bytes(b"Kaydara FBX Binary")

    cache_file = tmp_path / "scan_cache.json"
    scan1 = scan_asset_directory(root, cache_path=cache_file)
    assert [e.relative_path for e in scan1.entries] == [
        "b_tex.png",
        "sub/a_tex_dup.png",
        "unknown.fbx",
    ]
    assert scan1.cache_hits == 0
    assert scan1.cache_misses == 3
    assert len(scan1.duplicate_groups) == 1
    assert scan1.duplicate_groups[0]["files"] == ["b_tex.png", "sub/a_tex_dup.png"]

    # Second scan hits cache for all 3 unchanged files
    scan2 = scan_asset_directory(root, cache_path=cache_file)
    assert scan2.cache_hits == 3
    assert scan2.cache_misses == 0
    assert all(e.from_cache for e in scan2.entries)

    def _without_cache_flag(rows: list[dict[str, object]]) -> list[dict[str, object]]:
        return [{k: v for k, v in r.items() if k != "from_cache"} for r in rows]

    assert _without_cache_flag(scan1.to_dict()["entries"]) == _without_cache_flag(
        scan2.to_dict()["entries"]
    )
    assert isinstance(json.dumps(scan2.to_dict()), str)

    # Modifying a file invalidates only that file's cache entry
    Image.new("RGBA", (16, 16), (99, 20, 30, 255)).save(img_p2, format="PNG")
    scan3 = scan_asset_directory(root, cache_path=cache_file)
    assert scan3.cache_hits == 2
    assert scan3.cache_misses == 1
    assert len(scan3.duplicate_groups) == 0

    # Changing ScanOptions invalidates entire cache via config_digest
    scan4 = scan_asset_directory(
        root,
        options=ScanOptions(compute_pixel_fingerprints=True),
        cache_path=cache_file,
    )
    assert scan4.cache_hits == 0

    # Enforce max_scanned_files ceiling
    with pytest.raises(AssetLimitError):
        scan_asset_directory(
            root, options=ScanOptions(limits=AuditLimits(max_scanned_files=2))
        )

    # Enforce max_recursion_depth ceiling
    deep = root / "d1" / "d2" / "d3"
    deep.mkdir(parents=True)
    (deep / "leaf.png").write_bytes(img_p1.read_bytes())
    with pytest.raises(AssetLimitError):
        scan_asset_directory(
            root, options=ScanOptions(limits=AuditLimits(max_recursion_depth=2))
        )


def test_svg_doctype_after_long_prolog_comment_rejected(tmp_path: Path) -> None:
    # A comment longer than any fixed-size head window must not hide a DOCTYPE/ENTITY block.
    padded = tmp_path / "padded.svg"
    padded.write_text(
        '<?xml version="1.0"?>\n<!--' + "x" * 20_000 + "-->\n"
        '<!DOCTYPE svg [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        "<title>&b;</title></svg>",
        encoding="utf-8",
    )
    with pytest.raises(AssetSecurityError):
        parse_safe_svg_metadata(padded, AuditLimits())


@pytest.mark.parametrize(
    ("gltf_body", "expected_code"),
    [
        (
            '{"asset":{"version":"2.0"},"buffers":[{"byteLength":"abc"}]}',
            "corrupted_gltf",
        ),
        (
            '{"asset":{"version":"2.0"},"buffers":[{"byteLength":1e400}]}',
            "corrupted_gltf",
        ),
        (
            (
                '{"asset":{"version":"2.0"},'
                '"meshes":[{"primitives":[{"attributes":{"POSITION":0}}]}],'
                '"accessors":[{"bufferView":0,"componentType":5126,"type":"VEC3","count":1}],'
                '"bufferViews":[7],'
                '"buffers":[{"byteLength":12,'
                '"uri":"data:application/octet-stream;base64,AAAAAAAAAAAAAAAA"}]}'
            ),
            "corrupted_gltf",
        ),
        (
            (
                '{"asset":{"version":"2.0"},'
                '"buffers":[{"byteLength":4,"uri":"../../outside.bin"}]}'
            ),
            "path_traversal_detected",
        ),
    ],
)
def test_malformed_gltf_fields_become_findings_not_crashes(
    tmp_path: Path, gltf_body: str, expected_code: str
) -> None:
    from asset_pipeline.python.audit_engine import AuditConfig, run_project_audit

    proj = tmp_path / "proj"
    proj.mkdir()
    (tmp_path / "outside.bin").write_bytes(b"\x00" * 4)
    (proj / "bad.gltf").write_text(gltf_body, encoding="utf-8")
    rep = run_project_audit(proj, AuditConfig(godot_bin=""))
    codes = {f["code"] for a in rep["assets"] for f in a["findings"]}
    assert expected_code in codes
    assert rep["summary"]["passed"] is False
    # No raw exception text (which may carry absolute host paths) in the report.
    assert str(tmp_path) not in json.dumps(rep)
