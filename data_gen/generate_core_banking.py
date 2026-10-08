"""Synthetic core-banking extract for Larkspur Community Bank.

Produces four raw tables that mimic the nightly core-banking export:

    branch_reference.csv  SCD2 branch reference (42 branches + history rows)
    customers.csv         customer master
    accounts.csv          deposit accounts  (the contracted table)
    daily_balances.csv    end-of-day ledger balance per account per day

Every quality problem the gate must catch is injected on purpose and recorded
in ``_injected_violations.json`` so the tests can prove each check finds
exactly what was planted -- no more, no less.

The headline injection reproduces last quarter's incident: branch B017 has
TWO rows flagged ``is_current = True`` (a region re-org that opened a new row
without closing the old one). Any join to the branch reference on branch_id
alone fans out every B017 balance row into two.

Usage:
    python data_gen/generate_core_banking.py --out data/raw [--seed 42] [--as-of 2026-10-08T06:00:00]
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

N_BRANCHES = 42
N_CUSTOMERS = 1_200
N_ACCOUNTS = 1_800
N_DAYS = 45

CITIES = [
    ("Cedar Rapids", "IA"), ("Davenport", "IA"), ("Dubuque", "IA"), ("Waterloo", "IA"),
    ("Rochester", "MN"), ("Mankato", "MN"), ("St. Cloud", "MN"), ("Duluth", "MN"),
    ("Madison", "WI"), ("La Crosse", "WI"), ("Eau Claire", "WI"), ("Green Bay", "WI"),
    ("Peoria", "IL"), ("Rockford", "IL"), ("Springfield", "IL"), ("Champaign", "IL"),
]
REGIONS = ["North Central", "Central", "River Valley", "Lakes"]
PRODUCTS = {  # product: (share, median opening balance, rate range)
    "CHECKING": (0.45, 3_500, (0.0, 0.001)),
    "SAVINGS": (0.30, 9_000, (0.0025, 0.0150)),
    "MONEY_MARKET": (0.15, 28_000, (0.0150, 0.0350)),
    "CD": (0.10, 40_000, (0.0300, 0.0525)),
}
FIRST = ["Avery", "Jordan", "Riley", "Casey", "Morgan", "Taylor", "Quinn", "Reese",
         "Harper", "Rowan", "Emerson", "Dakota", "Hayden", "Parker", "Sawyer", "Finley"]
LAST = ["Lindqvist", "Okafor", "Brandt", "Novak", "Hughes", "Moreno", "Kowalski", "Tran",
        "Schmidt", "Larsen", "Patel", "Whitfield", "Duarte", "Bergstrom", "Nakamura", "Olsen"]


def _fmt_ts(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_branches(rng: random.Random, as_of: date) -> tuple[pd.DataFrame, dict]:
    rows = []
    for i in range(1, N_BRANCHES + 1):
        city, state = CITIES[(i - 1) % len(CITIES)]
        rows.append({
            "branch_id": f"B{i:03d}",
            "branch_name": f"{city} {['Main', 'North', 'South'][(i - 1) // len(CITIES)]}",
            "city": city,
            "state": state,
            "region": REGIONS[(i - 1) % len(REGIONS)],
            "effective_from": date(2015, 1, 1) + timedelta(days=rng.randint(0, 900)),
            "effective_to": None,
            "is_current": True,
        })
    df = pd.DataFrame(rows)

    # Legitimate SCD2 history: three branches were re-regioned, old row properly closed.
    history = []
    for bid, old_region in [("B005", "Lakes"), ("B023", "Central"), ("B031", "North Central")]:
        cur = df.loc[df.branch_id == bid].iloc[0].to_dict()
        new_from = date(2025, 7, 1)
        df.loc[df.branch_id == bid, "effective_from"] = new_from
        history.append({**cur, "region": old_region, "effective_from": date(2018, 1, 1),
                        "effective_to": new_from - timedelta(days=1), "is_current": False})

    # THE INCIDENT: B017 re-org opened a new current row but never closed the old one.
    cur = df.loc[df.branch_id == "B017"].iloc[0].to_dict()
    df.loc[df.branch_id == "B017", "effective_from"] = date(2018, 3, 1)
    history.append({**cur, "region": "River Valley", "effective_from": as_of - timedelta(days=60),
                    "effective_to": None, "is_current": True})

    df = pd.concat([df, pd.DataFrame(history)], ignore_index=True)
    df = df.sort_values(["branch_id", "effective_from"]).reset_index(drop=True)
    manifest = {
        "rows": len(df),
        "current_branches": N_BRANCHES,
        "legit_history_rows": 3,
        "double_current_branch_ids": ["B017"],
    }
    return df, manifest


def build_customers(rng: random.Random, as_of: date) -> tuple[pd.DataFrame, dict]:
    rows = []
    for i in range(1, N_CUSTOMERS + 1):
        rows.append({
            "customer_id": f"CUS{i:06d}",
            "full_name": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
            "home_branch_id": f"B{rng.randint(1, N_BRANCHES):03d}",
            "segment": "SMALL_BUSINESS" if rng.random() < 0.12 else "RETAIL",
            "customer_since": as_of - timedelta(days=rng.randint(30, 9000)),
            "kyc_status": "VERIFIED",
        })
    # Prospects with no accounts carry the customer-level violations so they
    # do not cascade into the accounts table.
    orphan_branch_ids, null_kyc_ids = [], []
    for j in range(4):
        cid = f"CUS{N_CUSTOMERS + 1 + j:06d}"
        orphan_branch_ids.append(cid)
        rows.append({"customer_id": cid, "full_name": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
                     "home_branch_id": "B099", "segment": "RETAIL",
                     "customer_since": as_of - timedelta(days=5), "kyc_status": "PENDING"})
    for j in range(3):
        cid = f"CUS{N_CUSTOMERS + 5 + j:06d}"
        null_kyc_ids.append(cid)
        rows.append({"customer_id": cid, "full_name": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
                     "home_branch_id": "B001", "segment": "RETAIL",
                     "customer_since": as_of - timedelta(days=3), "kyc_status": None})
    df = pd.DataFrame(rows)
    manifest = {
        "rows": len(df),
        "orphan_home_branch_customer_ids": orphan_branch_ids,
        "null_kyc_status_customer_ids": null_kyc_ids,
    }
    return df, manifest


def build_accounts(rng: random.Random, as_of: date, extract_ts: datetime) -> tuple[pd.DataFrame, dict]:
    products = list(PRODUCTS)
    weights = [PRODUCTS[p][0] for p in products]
    rows = []
    for i in range(1, N_ACCOUNTS + 1):
        product = rng.choices(products, weights)[0]
        lo, hi = PRODUCTS[product][2]
        status = rng.choices(["OPEN", "DORMANT", "CLOSED"], [0.90, 0.06, 0.04])[0]
        open_date = as_of - timedelta(days=rng.randint(120, 8000))
        close_date = None
        if status == "CLOSED":
            close_date = as_of - timedelta(days=rng.randint(N_DAYS + 5, 110))
        rows.append({
            "account_id": f"ACC{i:07d}",
            "customer_id": f"CUS{rng.randint(1, N_CUSTOMERS):06d}",
            "branch_id": f"B{rng.randint(1, N_BRANCHES):03d}",
            "product_type": product,
            "account_status": status,
            "open_date": open_date,
            "close_date": close_date,
            "interest_rate": round(rng.uniform(lo, hi), 4),
            "currency": "USD",
            "last_updated_at": _fmt_ts(extract_ts - timedelta(minutes=rng.randint(0, 60 * 24 * 30))),
        })
    df = pd.DataFrame(rows)
    # Guarantee the extract has at least one row stamped at extract time.
    df.loc[0, "last_updated_at"] = _fmt_ts(extract_ts)

    open_ids = df.loc[df.account_status == "OPEN", "account_id"].tolist()
    picked = rng.sample(open_ids[1:], 15)  # never touch the freshness anchor row
    dup_src, orphan_cust, orphan_branch, null_prod, bad_rate = (
        picked[0:2], picked[2:7], picked[7:10], picked[10:13], picked[13:15])

    for aid in orphan_cust:
        df.loc[df.account_id == aid, "customer_id"] = f"CUS9{rng.randint(10000, 99999)}"
    for aid, bad in zip(orphan_branch, ["B043", "B044", "B000"]):
        df.loc[df.account_id == aid, "branch_id"] = bad
    for aid in null_prod:
        df.loc[df.account_id == aid, "product_type"] = None
    for aid in bad_rate:  # rate keyed as percent instead of decimal
        df.loc[df.account_id == aid, "interest_rate"] = round(rng.uniform(3.0, 5.0), 2)

    # Duplicate key: core re-sent the account with an OLDER timestamp and stale status.
    dups = df[df.account_id.isin(dup_src)].copy()
    dups["account_status"] = "DORMANT"
    dups["last_updated_at"] = _fmt_ts(extract_ts - timedelta(days=40))
    df = pd.concat([df, dups], ignore_index=True)

    manifest = {
        "rows": len(df),
        "distinct_accounts": N_ACCOUNTS,
        "duplicate_account_ids": sorted(dup_src),
        "orphan_customer_account_ids": sorted(orphan_cust),
        "orphan_branch_account_ids": sorted(orphan_branch),
        "null_product_type_account_ids": sorted(null_prod),
        "out_of_range_rate_account_ids": sorted(bad_rate),
    }
    return df, manifest


def build_balances(rng: random.Random, accounts: pd.DataFrame, as_of: date,
                   excluded: set[str]) -> tuple[pd.DataFrame, dict]:
    days = [as_of - timedelta(days=N_DAYS - d) for d in range(N_DAYS)]  # ends yesterday
    acct = accounts.drop_duplicates("account_id")
    acct = acct[acct.account_status != "CLOSED"]
    series: dict[str, list[float]] = {}
    for a in acct.itertuples():
        median = PRODUCTS.get(a.product_type or "CHECKING", PRODUCTS["CHECKING"])[1]
        bal = max(100.0, rng.lognormvariate(0, 0.9) * median)
        vals = []
        for _ in days:
            if a.account_status == "OPEN":
                # Organic movement is bounded well below the 300% rule:
                # worst single day is +20% drift plus a deposit of 50% => +70%.
                bal *= 1 + max(-0.2, min(0.2, rng.gauss(0, 0.02)))
                if rng.random() < 0.07:
                    bal += bal * rng.uniform(0.05, 0.5)
            vals.append(round(bal, 2))
        series[a.account_id] = vals

    clean_ids = sorted(set(series) - excluded)
    chosen = rng.sample(clean_ids, 8 + 2 + 1 + 5)
    spike_ids, near_miss_ids, boundary_ids, null_ids = (
        chosen[:8], chosen[8:10], chosen[10:11], chosen[11:16])

    spike_days = {}
    for aid, factor in zip(spike_ids, [10, 100, 4.6, 6, 10, 12, 4.2, 25]):
        d = rng.randint(5, N_DAYS - 3)
        spike_days[aid] = days[d].isoformat()
        series[aid][d] = round(series[aid][d - 1] * factor, 2)   # fat-finger posting
        series[aid][d + 1] = series[aid][d - 1]                   # reversed next day
    for aid in near_miss_ids:  # +250%: large but legitimate, must NOT be flagged
        d = rng.randint(5, N_DAYS - 3)
        series[aid][d] = round(series[aid][d - 1] * 3.5, 2)
        series[aid][d + 1] = series[aid][d - 1]
    for aid in boundary_ids:  # exactly +300%: rule says MORE than 300%, must NOT flag
        d = rng.randint(5, N_DAYS - 3)
        series[aid][d] = round(series[aid][d - 1] * 4, 2)
        series[aid][d + 1] = series[aid][d - 1]

    rows = [{"account_id": aid, "balance_date": day, "ledger_balance": v,
             "available_balance": round(v * 0.98, 2) if v > 0 else v}
            for aid, vals in series.items() for day, v in zip(days, vals)]
    df = pd.DataFrame(rows)

    # Null ledger balances (core posted a row before the GL batch closed).
    null_rows = []
    for aid in null_ids:
        idx = df.index[(df.account_id == aid) & (df.balance_date == days[rng.randint(1, N_DAYS - 2)])][0]
        df.loc[idx, ["ledger_balance", "available_balance"]] = None
        null_rows.append(idx)

    # Orphans: balances for six accounts that do not exist in the account master.
    orphan_ids = [f"ACC9{rng.randint(100000, 999999)}" for _ in range(6)]
    orphan = pd.DataFrame([{"account_id": aid, "balance_date": day, "ledger_balance": 1_000.0,
                            "available_balance": 980.0} for aid in orphan_ids for day in days])

    # Feed re-send: one full day re-delivered for 40 accounts.
    redelivered_day = days[20]
    dup_pool = sorted(set(clean_ids) - set(chosen))
    dup_ids = rng.sample(dup_pool, 40)
    dups = df[(df.balance_date == redelivered_day) & df.account_id.isin(dup_ids)]

    df = pd.concat([df, orphan, dups], ignore_index=True)
    manifest = {
        "rows": len(df),
        "days": N_DAYS,
        "first_day": days[0].isoformat(),
        "last_day": days[-1].isoformat(),
        "spike_account_ids": sorted(spike_ids),
        "spike_days": spike_days,
        "near_miss_account_ids": sorted(near_miss_ids),
        "exact_300pct_account_ids": sorted(boundary_ids),
        "null_ledger_rows": len(null_rows),
        "orphan_account_ids": sorted(orphan_ids),
        "orphan_rows": len(orphan),
        "duplicate_key_rows": len(dups),
        "redelivered_day": redelivered_day.isoformat(),
    }
    return df, manifest


def generate(out_dir: Path, seed: int = 42, as_of: datetime | None = None) -> dict:
    as_of = (as_of or datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
    extract_ts = as_of - timedelta(hours=1)  # nightly extract landed an hour ago
    rng = random.Random(seed)
    business_date = as_of.date()

    branches, m_b = build_branches(rng, business_date)
    customers, m_c = build_customers(rng, business_date)
    accounts, m_a = build_accounts(rng, business_date, extract_ts)
    excluded = set().union(*[m_a[k] for k in m_a if k.endswith("_account_ids")])
    balances, m_bal = build_balances(rng, accounts, business_date, excluded)

    out_dir.mkdir(parents=True, exist_ok=True)
    branches.to_csv(out_dir / "branch_reference.csv", index=False)
    customers.to_csv(out_dir / "customers.csv", index=False)
    accounts.to_csv(out_dir / "accounts.csv", index=False)
    balances.to_csv(out_dir / "daily_balances.csv", index=False)

    manifest = {"seed": seed, "as_of": _fmt_ts(as_of), "extract_ts": _fmt_ts(extract_ts),
                "branch_reference": m_b, "customers": m_c, "accounts": m_a, "daily_balances": m_bal}
    (out_dir / "_injected_violations.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="data/raw", type=Path)
    p.add_argument("--seed", default=42, type=int)
    p.add_argument("--as-of", default=None,
                   help="UTC run time, e.g. 2026-10-08T06:00:00 (default: now)")
    args = p.parse_args()
    as_of = datetime.fromisoformat(args.as_of).replace(tzinfo=timezone.utc) if args.as_of else None
    m = generate(args.out, args.seed, as_of)
    print(f"Generated raw extract in {args.out} (as_of {m['as_of']}): "
          f"{m['branch_reference']['rows']} branch rows, {m['customers']['rows']} customers, "
          f"{m['accounts']['rows']} accounts, {m['daily_balances']['rows']:,} balance rows")


if __name__ == "__main__":
    main()
