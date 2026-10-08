"""Shared fixtures.

Two kinds of test live in this suite (see pytest.ini markers):

* ``detection`` -- run against the RAW extract and assert each check finds
  exactly the violations the generator planted. These prove the checks have
  teeth; a check that finds nothing on dirty data is worthless.
* ``gate`` -- run against STAGING and MARTS and assert zero violations. These
  are what block a merge.

If LARKSPUR_DATA_DIR is set (CI does this after running the pipeline step), the
fixtures read that directory. Otherwise the suite generates and builds its
own copy in a temp directory, so ``pytest`` works on a clean checkout.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from data_gen.generate_core_banking import generate  # noqa: E402
from pipeline.run import build  # noqa: E402

CONTRACT_PATH = ROOT / "contracts" / "accounts.contract.yaml"


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory) -> Path:
    env = os.environ.get("LARKSPUR_DATA_DIR")
    if env:
        return Path(env)
    d = tmp_path_factory.mktemp("larkspur")
    generate(d / "raw", seed=42)
    build(d)
    return d


@pytest.fixture(scope="session")
def manifest(data_dir) -> dict:
    return json.loads((data_dir / "raw" / "_injected_violations.json").read_text(encoding="utf-8"))


def _load(folder: Path) -> dict[str, pd.DataFrame]:
    return {p.stem: pd.read_csv(p) for p in sorted(folder.glob("*.csv"))}


@pytest.fixture(scope="session")
def raw(data_dir) -> dict[str, pd.DataFrame]:
    return _load(data_dir / "raw")


@pytest.fixture(scope="session")
def staging(data_dir) -> dict[str, pd.DataFrame]:
    return _load(data_dir / "staging")


@pytest.fixture(scope="session")
def marts(data_dir) -> dict[str, pd.DataFrame]:
    return _load(data_dir / "marts")


@pytest.fixture(scope="session")
def contract() -> dict:
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def contract_types(contract) -> dict[str, str]:
    return {c["name"]: c["type"] for c in contract["schema"]["columns"]}


def current_branches(dim_branch: pd.DataFrame) -> pd.DataFrame:
    return dim_branch[dim_branch.is_current.astype(str).str.lower() == "true"]


def fmt(df: pd.DataFrame, n: int = 10) -> str:
    """Failure messages show the offending rows, not just a count."""
    return f"{len(df)} offending rows; first {min(n, len(df))}:\n{df.head(n).to_string()}"
