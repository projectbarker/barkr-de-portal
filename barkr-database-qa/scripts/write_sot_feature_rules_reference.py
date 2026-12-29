import json
import argparse
import re
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = PROJECT_ROOT / "config"
SOT_RULES_DIR = CONFIG_DIR / "sot_feature_rules"
OUTPUT_PATH = CONFIG_DIR / "SOT_FEATURE_RULES_REFERENCE.md"


def runtime_missing_text_keys():
    """The features JSON QA accepts as null/N/A today, from the same function the checks use."""
    import sys
    sys.path.insert(0, str(PROJECT_ROOT))
    from src.file_qa_engine import SHARED, _missing_text_columns
    from src.rule_loader import load_rules
    return _missing_text_columns(load_rules(CONFIG_DIR / "qa_rules.json")), SHARED


def main(assets=None) -> int:
    index_path = SOT_RULES_DIR / "index.json"
    index_data = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    lines = [
        "# SOT Feature Rules Reference",
        "",
        "Source folder: `config/sot_feature_rules`",
        "Source workbooks: `" + "`, `".join(index_data.get("source_workbooks") or [index_data.get("source_workbook", "unknown")]) + "`",
        "",
        "This document summarizes the feature-level QA rules generated from the SOT workbook.",
        "",
    ]
    missing_text, shared = runtime_missing_text_keys()
    for path in sorted(SOT_RULES_DIR.glob("*.json")):
        if path.name == "index.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        covered = missing_text.get(str(data.get("asset_type", path.stem)).strip().lower(), set()) | missing_text[shared]
        lines.extend(
            [
                f"## {data.get('asset_type', path.stem)}",
                "",
                f"Feature count: {data.get('feature_count', 0)}",
                "",
                "| Feature | Data Type | Definition | Sample | Rules | Severity |",
                "|---|---|---|---|---|---|",
            ]
        )
        for feature, config in data.get("features", {}).items():
            rules = ", ".join(config.get("rules", []))
            if (config.get("missing_value", {}).get("representations") == [None, "N/A"]
                    or config.get("json_key_normalized", feature) in covered):
                rules = ", ".join(filter(None, [rules, "missing text: null or N/A"]))
            lines.append(
                "| `{feature}` | {data_type} | {definition} | {sample} | {rules} | {severity} |".format(
                    feature=escape_markdown(feature),
                    data_type=escape_markdown(config.get("data_type")),
                    definition=escape_markdown(config.get("definition")),
                    sample=escape_markdown(config.get("sample")),
                    rules=escape_markdown(rules),
                    severity=escape_markdown(config.get("severity")),
                )
            )
        lines.append("")
    rendered = "\n".join(lines)
    if assets and OUTPUT_PATH.exists():
        original = OUTPUT_PATH.read_text(encoding="utf-8")
        sections = {part.splitlines()[0][3:].lower(): part for part in re.split(r'(?=^## )', rendered, flags=re.M) if part.startswith('## ')}
        for asset in assets:
            pattern = rf'^## {re.escape(asset)}\n.*?(?=^## |\Z)'
            original = re.sub(pattern, lambda _match: sections[asset.lower()], original, flags=re.M | re.S | re.I)
        source_line = next(line for line in lines if line.startswith('Source workbooks:'))
        rendered = re.sub(r'^Source workbooks:.*$', lambda _match: source_line, original, flags=re.M)
    OUTPUT_PATH.write_text(rendered, encoding="utf-8")
    print(f"Wrote {OUTPUT_PATH}")
    return 0


def escape_markdown(value) -> str:
    if value is None:
        return ""
    return str(value).replace("\n", " ").replace("|", "\\|")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument('--asset', action='append', help='Refresh only these asset sections, preserving other assets.')
    raise SystemExit(main(parser.parse_args().asset))
