# Simple Table Migration Prototype

This small prototype extracts DDL for 1-3 source tables, saves reviewable SQL files, and can deploy those files to a configured Target account. It does not migrate data or complex objects.

For the separate `CUSTOMERS` and `ORDERS` data migration prototype, see [PROTOTYPE_DATA_MIGRATION_README.md](PROTOTYPE_DATA_MIGRATION_README.md).

## GitHub configuration

Reuse these repository variables:

- `SOURCE_ACCOUNT_1`, `SOURCE_USER_1`, `SOURCE_ROLE_1`, `SOURCE_WAREHOUSE_1`, `SOURCE_DATABASE_1`, `SOURCE_SCHEMA_1`
- `TARGET_ACCOUNT_1`, `TARGET_USER_1`, `TARGET_ROLE_1`, `TARGET_WAREHOUSE_1`, `TARGET_DATABASE_1`, `TARGET_SCHEMA_1`

Reuse `SOURCE_PASSWORD` and `TARGET_PASSWORD` secrets.

## Execute in GitHub Actions

1. Open **Actions** and select **5. Prototype Table Migration**.
2. Choose `extract`. The `tables` input defaults to `CUSTOMERS, ORDERS, ACTIVE_CUSTOMERS`; replace or edit it to select 1-3 other actual table names in the configured Source database/schema, then run.
3. Review the generated `prototype_ddl/*.sql` files.
4. Choose `deploy`, leave `confirm_deploy=false`, and run the local review/dry-run step.
5. After review, choose `deploy` again and set `confirm_deploy=true`.
6. Choose `verify` and enter the same table names.

The deploy workflow prints rendered SQL but never prints passwords. `confirm_deploy=true` is still a manual approval for live Target execution.
The extraction step first discovers tables in `SOURCE_DATABASE_1.SOURCE_SCHEMA_1` using `INFORMATION_SCHEMA.TABLES`. It will not create Source tables or run `GET_DDL` for a requested name unless that name is present in the discovery result; missing names produce an error that lists available tables.
For a Source configured as `SNOWFLAKE_LEARNING_DB.PRACTICE`, repository variables `SOURCE_DATABASE_1` and `SOURCE_SCHEMA_1` must resolve to those values. The default names are examples of tables available in that schema; configure and override the input if Source contents or repository variables differ.

## Local checks

From the repository, using the existing virtual environment:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv310\Scripts\Activate.ps1
python -m unittest discover -s tests -p "test_*.py"
```

Static/local checks do not connect to Snowflake.

To review deployment SQL locally, set the required `TARGET_*` environment variables and run:

```powershell
python scripts/python/prototype_table_migration.py deploy
```

This dry-run prints files and does not connect to Snowflake.

To execute locally or verify live tables:

```powershell
python scripts/python/prototype_table_migration.py deploy --execute
python scripts/python/prototype_table_migration.py verify --tables "TABLE_A,TABLE_B"
```

These commands connect to Snowflake and require credentials.

## Sample files

`prototype_ddl/samples/` contains optional, local examples for 3 beginner tables:

- `PROTOTYPE_CUSTOMERS.sql`
- `PROTOTYPE_ORDERS.sql`
- `PROTOTYPE_PRODUCTS.sql`

These names are beginner examples only and are separate from the workflow's real-table defaults. The extraction flow does not use or create these sample tables. Copy or adapt reviewed files into `prototype_ddl/*.sql` only after confirming their target names and structure. They use `CREATE TABLE IF NOT EXISTS` and do not overwrite existing tables.

## Expected output

- Extract: one reviewable SQL file per requested table under `prototype_ddl/`.
- Deploy review: rendered SQL printed without credentials.
- Deploy execute: `Executed <file>` lines.
- Verify: `PASS <table>` lines, or `FAIL <table>` and a missing-table error.

## Troubleshooting

- Missing variable: confirm the repository variable names, especially `*_1`.
- Password missing: confirm the `SOURCE_PASSWORD` or `TARGET_PASSWORD` secret.
- Account mismatch: confirm the configured account value is intended and matches the connected account.
- Invalid identifier: use ordinary letters, underscore, or dollar signs and start with a letter or underscore.
- Table not found: confirm spelling and that it exists in the Source or Target database/schema.
- Existing table: the prototype uses `CREATE TABLE IF NOT EXISTS` and should not replace it. Compare the reviewed DDL before deployment.
