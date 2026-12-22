# Prototype Source-to-Target Data Migration

This is a small, beginner-friendly data migration for the `CUSTOMERS` and `ORDERS` prototype tables. The Python script reads rows from Source, then replaces the corresponding data in Target. It uses the existing `snowflake-connector-python` dependency and does not introduce a migration framework.

The script and workflow are intentionally separate from the existing DDL prototype. Source connections are used only for `SELECT`, `COUNT(*)`, session context, and account verification; the script has no Source insert, update, delete, truncate, or drop statements.

## GitHub variables and secrets

Configure these repository variables under **Settings > Secrets and variables > Actions > Variables**:

- `SOURCE_ACCOUNT_1`
- `SOURCE_USER_1`
- `SOURCE_ROLE_1`
- `SOURCE_WAREHOUSE_1`
- `SOURCE_DATABASE_1`
- `SOURCE_SCHEMA_1`
- `TARGET_ACCOUNT_1`
- `TARGET_USER_1`
- `TARGET_ROLE_1`
- `TARGET_WAREHOUSE_1`
- `TARGET_DATABASE_1`
- `TARGET_SCHEMA_1`

For the learning example, set the Source and Target database/schema values to `SNOWFLAKE_LEARNING_DB` and `PRACTICE`. Source and Target may be different accounts.

Configure these repository secrets under **Settings > Secrets and variables > Actions > Secrets**:

- `SOURCE_PASSWORD`
- `TARGET_PASSWORD`

Do not add passwords or connection strings containing credentials to workflow files or source code.

## Run the workflow

The workflow is `.github/workflows/6_prototype_data_migration.yml`. It is triggered only by manual `workflow_dispatch`; it does not run automatically on pushes.

1. Open **Actions**.
2. Select **6. Prototype Data Migration**.
3. Choose `dry-run` and run it to connect to both accounts, print the Source table names and row counts, and show current Target counts without changing data.
4. Review the counts and confirm that `CUSTOMERS` and `ORDERS` exist in both configured database/schemas and that Target is the intended destination.
5. Run the workflow again with mode `execute`.
6. Set `confirm_execute=true` to perform the manually approved migration.

If `execute` is selected without confirmation, the workflow runs the review/dry-run and stops; it does not migrate data.

## What execution does

For each table, the script:

1. Reads explicit columns from Source.
2. Fetches all Source rows.
3. Starts a Target transaction.
4. Deletes existing rows from the corresponding Target table and inserts the fetched rows using explicit Target column lists.
5. Compares Source and Target row counts and reports `SUCCESS` or `FAILURE`.

For this prototype, each Target table uses a full refresh: delete existing rows and insert the complete fetched Source result in one transaction. Repeated runs therefore replace the table contents instead of appending duplicates. If any refresh statement fails, the transaction is rolled back. Confirm that replacing Target table data is acceptable before execution.

The explicit column lists are:

- `CUSTOMERS`: `CUSTOMER_ID, FIRST_NAME, LAST_NAME, EMAIL, AGE, CITY, SALARY, IS_ACTIVE, JOINING_DATE`
- `ORDERS`: `ORDER_ID, CUSTOMER_ID, ORDER_DATE, ORDER_AMOUNT, ORDER_STATUS`

## Verify in Snowflake

Run equivalent queries in the configured Target account/database/schema:

```sql
USE DATABASE SNOWFLAKE_LEARNING_DB;
USE SCHEMA PRACTICE;

SELECT COUNT(*) AS CUSTOMERS_ROWS FROM CUSTOMERS;
SELECT COUNT(*) AS ORDERS_ROWS FROM ORDERS;

SELECT * FROM CUSTOMERS LIMIT 10;
SELECT * FROM ORDERS LIMIT 10;
```

Compare these counts and samples with Source:

```sql
USE DATABASE SNOWFLAKE_LEARNING_DB;
USE SCHEMA PRACTICE;

SELECT COUNT(*) AS CUSTOMERS_ROWS FROM CUSTOMERS;
SELECT COUNT(*) AS ORDERS_ROWS FROM ORDERS;
```

Execution succeeds only when the GitHub Actions log reports `SUCCESS` for both tables.

## Local syntax checks

No real migration is performed by syntax or unit tests. To compile the script locally:

```powershell
python -m py_compile scripts/python/migrate_prototype_data.py
python -m unittest discover -s tests -p "test_*.py"
```

For an actual local dry-run or execution, set the `SOURCE_*` and `TARGET_*` environment variables (including passwords in the local environment, not in repository files), install `snowflake-connector-python`, and run:

```powershell
python scripts/python/migrate_prototype_data.py
python scripts/python/migrate_prototype_data.py --execute
```
