"""Compare identical canonical report input through preserved/current Word renderers.

Offline synthetic case only. The baseline archive is the pre-edit working tree,
not Git HEAD (which omits the user's earlier uncommitted improvements).
"""
import argparse
import ast
import copy
import json
from pathlib import Path
import shutil
import sys
import types
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-archive", required=True)
    parser.add_argument("--output", default="audit/midland_fixes_20261112/layout")
    args = parser.parse_args()
    from tools import _report_quality_fixture as FX
    tmp = FX.tmpdir("midland_layout_")
    FX.offline(tmp)
    from backend.api import report as current
    with zipfile.ZipFile(args.baseline_archive) as archive:
        old_source = archive.read("backend/api/report.py").decode("utf-8")
    new_source = Path(current.__file__).read_text(encoding="utf-8")
    definitions = lambda source: {n.name: ast.dump(n, include_attributes=False) for n in ast.parse(source).body
                                  if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    old_defs, new_defs = definitions(old_source), definitions(new_source)
    design_functions = [name for name in old_defs if "docx" in name or name in
                        ("_fire_pdf_story", "_items_table_pdf", "_photo_ratio", "fire_photo_plan")]
    assert all(old_defs[name] == new_defs[name] for name in design_functions), "Renderer design changed"
    baseline = types.ModuleType("_midland_baseline_report")
    baseline.__file__ = current.__file__
    sys.modules[baseline.__name__] = baseline
    exec(compile(old_source, current.__file__, "exec"), baseline.__dict__)
    case = FX.fire_case()
    harness = FX.Harness(case, "synthetic_layout_baseline")
    fields = harness.prepare_narrative()
    report = harness.generate(fields)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    current_path = Path(current._render_docx(copy.deepcopy(report), harness.sid))
    shutil.copyfile(current_path, out / "current.docx")
    baseline_path = Path(baseline._render_docx(copy.deepcopy(report), harness.sid))
    shutil.copyfile(baseline_path, out / "baseline.docx")
    with zipfile.ZipFile(out / "current.docx") as new, zipfile.ZipFile(out / "baseline.docx") as old:
        members = sorted(set(new.namelist()) | set(old.namelist()))
        differences = [name for name in members if name not in new.namelist() or name not in old.namelist()
                       or new.read(name) != old.read(name)]
    result = {"renderer_functions_unchanged": design_functions, "docx_members_compared": len(members),
              "different_members": differences, "network_calls": FX.NET["calls"], "synthetic_only": True}
    (out / "comparison.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    assert not differences, "DOCX package differs from preserved renderer"
    assert FX.NET["calls"] == 0


if __name__ == "__main__":
    main()
