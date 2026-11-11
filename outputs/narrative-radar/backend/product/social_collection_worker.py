"""Fixed local XHS worker, callable without Codex or a model-controlled shell."""
import argparse
import json
from pathlib import Path

from backend.adapters.social_browser_collector import collect, metadata_view
from backend.product.social_collection_jobs import pack, validate_scope


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    spec, output = args.spec.resolve(), args.output.resolve()
    private = (root / ".private-social/social-collection/runs").resolve()
    if (not spec.is_relative_to(private) or not output.is_relative_to(private) or spec.parent != output.parent
            or output.name != "result.json" or spec.name != "spec.json" or output.exists() or spec.stat().st_size > 4000):
        raise ValueError("Fixed fresh private worker paths required")
    supplied = json.loads(spec.read_text(encoding="utf8"))
    scope = validate_scope(supplied.get("query"), supplied.get("max_details"))
    if supplied != scope:
        raise ValueError("Fixed XHS scope required")
    result = collect(root, "xiaohongshu", [scope["query"]], max_details=scope["max_details"], channel="msedge", output=output,
                     navigation_mode="visible_ui")
    print(pack(metadata_view(result)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
