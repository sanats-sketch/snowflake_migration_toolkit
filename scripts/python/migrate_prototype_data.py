import argparse
import os
import re
import sys

import snowflake.connector


IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")

TABLE_COLUMNS = {
    "CUSTOMERS": [
        "CUSTOMER_ID",
        "FIRST_NAME",
        "LAST_NAME",
        "EMAIL",
        "AGE",
        "CITY",
        "SALARY",
        "IS_ACTIVE",
        "JOINING_DATE",
    ],
    "ORDERS": [
        "ORDER_ID",
        "CUSTOMER_ID",
        "ORDER_DATE",
        "ORDER_AMOUNT",
        "ORDER_STATUS",
    ],
}


def quote_identifier(value):
    if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"Invalid Snowflake identifier: {value}")
    return f'"{value}"'


def require_env(prefix):
    names = ("ACCOUNT", "USER", "PASSWORD", "ROLE", "WAREHOUSE", "DATABASE", "SCHEMA")
    config = {}
    for name in names:
        key = f"{prefix}_{name}"
        value = os.getenv(key)
        if not value:
            raise ValueError(f"Missing required environment variable: {key}")
        config[name.lower()] = value
    return config


def connect(config):
    return snowflake.connector.connect(
        user=config["user"],
        password=config["password"],
        account=config["account"],
        warehouse=config["warehouse"],
        database=config["database"],
        schema=config["schema"],
        role=config["role"],
    )


def qualified_table(database, schema, table):
    return ".".join(
        quote_identifier(part)
        for part in (database, schema, table)
    )


def normalize(value):
    return re.sub(r"\s+", "", str(value or "")).upper()


def verify_account(connection, expected_account):
    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            SELECT CURRENT_ACCOUNT(), COALESCE(CURRENT_ACCOUNT_NAME(), ''),
                   COALESCE(CURRENT_ORGANIZATION_NAME(), ''),
                   COALESCE(CURRENT_REGION(), '')
            """
        )
        locator, account_name, organization, region = cursor.fetchone()
        locator = normalize(locator)
        account_name = normalize(account_name)
        organization = normalize(organization)
        region = normalize(region)
        org_account = (
            f"{organization}-{account_name}"
            if organization and account_name
            else ""
        )
        locator_region = f"{locator}.{region}" if locator and region else locator
        expected = normalize(expected_account)
        if expected not in {org_account, locator, locator_region}:
            raise ValueError(
                f"Connected account mismatch: expected {expected}, "
                f"found {org_account or locator}"
            )
    finally:
        cursor.close()


def row_count(connection, database, schema, table):
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"SELECT COUNT(*) FROM {qualified_table(database, schema, table)}"
        )
        return cursor.fetchone()[0]
    finally:
        cursor.close()


def prepare_connection(connection, database, schema):
    cursor = connection.cursor()
    try:
        cursor.execute(f"USE DATABASE {quote_identifier(database)}")
        cursor.execute(
            f"USE SCHEMA {quote_identifier(database)}.{quote_identifier(schema)}"
        )
    finally:
        cursor.close()


def fetch_source_rows(connection, database, schema, table, columns):
    cursor = connection.cursor()
    try:
        column_sql = ", ".join(quote_identifier(column) for column in columns)
        cursor.execute(
            f"SELECT {column_sql} FROM "
            f"{qualified_table(database, schema, table)}"
        )
        return cursor.fetchall()
    finally:
        cursor.close()


def insert_target_rows(connection, database, schema, table, columns, rows):
    cursor = connection.cursor()
    try:
        column_sql = ", ".join(quote_identifier(column) for column in columns)
        placeholders = ", ".join(["%s"] * len(columns))
        target = qualified_table(database, schema, table)
        cursor.execute("BEGIN")
        try:
            cursor.execute(f"DELETE FROM {target}")
            if rows:
                cursor.executemany(
                    f"INSERT INTO {target} ({column_sql}) VALUES ({placeholders})",
                    rows,
                )
            cursor.execute("COMMIT")
        except Exception:
            cursor.execute("ROLLBACK")
            raise
    finally:
        cursor.close()


def run(execute):
    source = require_env("SOURCE")
    target = require_env("TARGET")

    source_connection = connect(source)
    target_connection = connect(target)
    try:
        verify_account(source_connection, source["account"])
        verify_account(target_connection, target["account"])
        prepare_connection(
            source_connection, source["database"], source["schema"]
        )
        prepare_connection(
            target_connection, target["database"], target["schema"]
        )

        source_counts = {}
        print("Source tables and row counts:")
        for table in TABLE_COLUMNS:
            source_counts[table] = row_count(
                source_connection,
                source["database"],
                source["schema"],
                table,
            )
            print(f"{table}: {source_counts[table]}")

        if not execute:
            print("DRY-RUN: no data changes will be made.")
            for table in TABLE_COLUMNS:
                target_count = row_count(
                    target_connection,
                    target["database"],
                    target["schema"],
                    table,
                )
                print(f"Target {table} current row count: {target_count}")
            return

        print("Executing data migration.")
        for table, columns in TABLE_COLUMNS.items():
            rows = fetch_source_rows(
                source_connection,
                source["database"],
                source["schema"],
                table,
                columns,
            )
            insert_target_rows(
                target_connection,
                target["database"],
                target["schema"],
                table,
                columns,
                rows,
            )
            print(f"Migrated {len(rows)} rows to {table}.")

        failed = False
        print("Source-to-Target row count verification:")
        for table in TABLE_COLUMNS:
            source_count = row_count(
                source_connection,
                source["database"],
                source["schema"],
                table,
            )
            target_count = row_count(
                target_connection,
                target["database"],
                target["schema"],
                table,
            )
            success = source_count == target_count
            print(
                f"{'SUCCESS' if success else 'FAILURE'} {table}: "
                f"Source={source_count}, Target={target_count}"
            )
            failed = failed or not success
        if failed:
            raise RuntimeError("One or more row-count comparisons failed.")
    finally:
        source_connection.close()
        target_connection.close()


def main():
    parser = argparse.ArgumentParser(
        description="Simple prototype data migration from Source to Target"
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Perform the migration; without this flag, run dry-run/review only.",
    )
    args = parser.parse_args()
    try:
        run(args.execute)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
