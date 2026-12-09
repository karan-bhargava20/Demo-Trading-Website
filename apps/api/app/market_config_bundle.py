"""Bundle the root market configuration for Render's API-only Docker context."""

import argparse
from pathlib import Path

import yaml


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    api = Path(__file__).resolve().parent.parent
    config = api.parents[1] / "config"
    output = api / "market-config.yaml"
    bundle = {name: yaml.safe_load((config / name).read_text(encoding="utf-8")) for name in
              ("instruments.yaml", "tick_sizes.yaml", "holidays.yaml", "rules.yaml")}
    contents = "# Generated from config/ by python -m app.market_config_bundle.\n" + yaml.safe_dump(bundle, sort_keys=False)
    if args.check:
        if not output.exists() or output.read_text(encoding="utf-8") != contents:
            print("Regenerate market-config.yaml before deploying.")
            return 1
    else:
        output.write_text(contents, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
