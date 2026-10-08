"""Expected schemas for tables that are NOT under a data contract.

The accounts table is deliberately absent: its schema lives in
contracts/accounts.contract.yaml, which is the single source of truth that
both the validator and the tests read.
"""

BRANCH_REFERENCE = {
    "branch_id": "string",
    "branch_name": "string",
    "city": "string",
    "state": "string",
    "region": "string",
    "effective_from": "date",
    "effective_to": "date",
    "is_current": "boolean",
}

CUSTOMERS = {
    "customer_id": "string",
    "full_name": "string",
    "home_branch_id": "string",
    "segment": "string",
    "customer_since": "date",
    "kyc_status": "string",
}

DAILY_BALANCES = {
    "account_id": "string",
    "balance_date": "date",
    "ledger_balance": "decimal",
    "available_balance": "decimal",
}

FCT_DEPOSITS_DAILY_BRANCH = {
    "balance_date": "date",
    "branch_id": "string",
    "branch_name": "string",
    "region": "string",
    "account_count": "integer",
    "total_ledger_balance": "decimal",
    "avg_ledger_balance": "decimal",
}
