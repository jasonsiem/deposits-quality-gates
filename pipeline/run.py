"""Build staging and marts from a raw extract.

    python -m pipeline.run --data data [--only staging]

``--only staging`` builds just the producer side. The contract job uses it so
the accounts table is validated even when a consumer mart fails to build --
otherwise a crash downstream would hide the upstream cause.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from pipeline import marts, staging


def build(data_dir: Path, only: str | None = None) -> dict[str, int]:
    counts = staging.run(data_dir / "raw", data_dir / "staging", data_dir / "quarantine")
    if only != "staging":
        counts.update(marts.run(data_dir / "staging", data_dir / "marts"))
    return counts


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data", type=Path)
    p.add_argument("--only", choices=["staging"])
    args = p.parse_args()
    for table, n in build(args.data, args.only).items():
        print(f"  {table:<28}{n:>8,}")


if __name__ == "__main__":
    main()
