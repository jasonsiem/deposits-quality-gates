"""Package a built pipeline run into a versioned release bundle.

release/
  contract/accounts.contract.yaml   the contract version this release honours
  staging/*.csv                     contracted + supporting staging tables
  marts/*.csv                       what the CFO packet reads
  quarantine/*.csv                  reconciling items
  RELEASE.json                      sha, run, env, row counts, contract version
"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data", default="data", type=Path)
    p.add_argument("--out", default="release", type=Path)
    p.add_argument("--env", default="staging")
    p.add_argument("--sha", required=True)
    p.add_argument("--run", required=True)
    a = p.parse_args()

    if a.out.exists():
        shutil.rmtree(a.out)
    for sub in ("staging", "marts", "quarantine"):
        shutil.copytree(a.data / sub, a.out / sub)
    (a.out / "contract").mkdir(parents=True)
    contract_src = ROOT / "contracts" / "accounts.contract.yaml"
    shutil.copy(contract_src, a.out / "contract" / contract_src.name)

    contract = yaml.safe_load(contract_src.read_text(encoding="utf-8"))
    counts = {f"{f.parent.name}/{f.name}": sum(1 for _ in f.open(encoding="utf-8")) - 1
              for f in sorted(a.out.glob("*/*.csv"))}
    meta = {"environment": a.env, "git_sha": a.sha, "run": a.run,
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "contract": {"id": contract["contract_id"], "version": contract["version"]},
            "row_counts": counts}
    (a.out / "RELEASE.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
