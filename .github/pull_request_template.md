## What changes

## Contract impact
- [ ] No change to `staging.accounts` shape, types, nullability, ranges or SLA
- [ ] Non-breaking contract change — minor version bumped in `contracts/accounts.contract.yaml`
- [ ] Breaking contract change — major version bumped **and** every consumer in `consumers:` has a `change_approvals` entry

## Join / grain changes
- [ ] This PR changes a join or a grain. If ticked, say why the join is still many-to-one:

## Rollback
If this misbehaves in staging: `rollback-staging` to the previous `staging-N` tag (docs/ROLLBACK.md).
