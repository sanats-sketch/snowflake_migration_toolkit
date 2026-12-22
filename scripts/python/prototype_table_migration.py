import argparse
import os
import re
import sys
from pathlib import Path

import snowflake.connector


REPO_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_DIR = REPO_ROOT / "prototype_ddl"
SAMPLE_DIR = REPO_ROOT / "prototype_ddl" / "samples"
IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def quote_identifier(value):
    if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"Invalid Snowflake identifier: {value}")
    return f'"{value.replace(chr(34), chr(34) * 2)}"'


def require_env(prefix):
    names = (
        "ACCOUNT",
        "USER",
        "PASSWORD",
        "ROLE",
        "WAREHOUSE",
        "DATABASE",
        "SCHEMA",
    )
    result = {}
    for name in names:
        key = f"{prefix}_{name}"
        value = os.getenv(key)
        if not value:
            raise ValueError(f"Missing required environment variable: {key}")
        result[name.lower()] = value
    return result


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


def normalize(value):
    return re.sub(r"\s+", "", str(value or "")).upper()


def verify_account(conn, expected_account):
    cur = conn.cursor()
    cur.execute(
        """
        SELECT CURRENT_ACCOUNT(), COALESCE(CURRENT_ACCOUNT_NAME(), ''),
               COALESCE(CURRENT_ORGANIZATION_NAME(), ''),
               COALESCE(CURRENT_REGION(), '')
        """
    )
    locator, account_name, organization, region = cur.fetchone()
    locator = normalize(locator)
    account_name = normalize(account_name)
    organization = normalize(organization)
    region = normalize(region)
    org_account = f"{organization}-{account_name}" if organization and account_name else ""
    locator_region = f"{locator}.{region}" if locator and region else locator
    expected = normalize(expected_account)
    if expected not in {org_account, locator, locator_region}:
        raise ValueError(
            f"Connected account mismatch: expected {expected}, found {org_account or locator}"
        )


def clean_extracted_ddl(ddl, source_database, source_schema):
    cleaned = ddl.strip()
    cleaned = re.sub(
        rf'(?i)(?:\"?{re.escape(source_database)}\"?\.|'
        rf'\"?{re.escape(source_schema)}\"?\.)',
        "",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)\bCREATE\s+OR\s+REPLACE\s+TABLE\b",
        "CREATE TABLE IF NOT EXISTS",
        cleaned,
        count=1,
    )
    cleaned = re.sub(
        r"(?i)\bCREATE\s+TABLE\b(?!\s+IF\s+NOT\s+EXISTS)",
        "CREATE TABLE IF NOT EXISTS",
        cleaned,
        count=1,
    )
    return cleaned


def parse_table_list(value):
    tables = [item.strip() for item in value.split(",") if item.strip()]
    if not 1 <= len(tables) <= 3:
        raise ValueError("Provide between 1 and 3 table names.")
    for table in tables:
        if not IDENTIFIER_RE.fullmatch(table):
            raise ValueError(f"Invalid table name: {table}")
    if len(set(t.upper() for t in tables)) != len(tables):
        raise ValueError("Table names must be unique.")
    return tables


def discover_available_tables(cursor, database, schema):
    cursor.execute(
        """
        SELECT TABLE_NAME
        FROM INFORMATION_SCHEMA.TABLES
        WHERE TABLE_CATALOG = %s AND TABLE_SCHEMA = %s
        """,
        (database.upper(), schema.upper()),
    )
    tables = {
        str(row[0])
        for row in cursor.fetchall()
        if row and row[0]
    }
    return sorted(tables, key=str.upper)


def validate_requested_tables(table_names, available_tables, database, schema):
    available_by_upper = {table.upper(): table for table in available_tables}
    missing = [table for table in table_names if table.upper() not in available_by_upper]
    if missing:
        available_text = ", ".join(available_tables) if available_tables else "(none)"
        raise ValueError(
            f"Requested source table(s) not found in {database}.{schema}: "
            f"{', '.join(missing)}. Available tables: {available_text}"
        )
    return [available_by_upper[table.upper()] for table in table_names]


def extract_tables(table_names):
    config = require_env("SOURCE")
    quote_identifier(config["database"])
    quote_identifier(config["schema"])
    conn = connect(config)
    try:
        verify_account(conn, config["account"])
        cur = conn.cursor()
        cur.execute(
            f"USE SCHEMA {quote_identifier(config['database'])}.{quote_identifier(config['schema'])}"
        )
        available_tables = discover_available_tables(
            cur, config["database"], config["schema"]
        )
        resolved_tables = validate_requested_tables(
            table_names,
            available_tables,
            config["database"],
            config["schema"],
        )
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        generated = []
        for requested_table, resolved_table in zip(table_names, resolved_tables):
            qualified_table = ".".join(
                quote_identifier(part)
                for part in (config["database"], config["schema"], resolved_table)
            )
            cur.execute("SELECT GET_DDL('TABLE', %s)", (qualified_table,))
            row = cur.fetchone()
            if not row or not row[0]:
                raise ValueError(
                    f"Source table DDL unavailable: {requested_table} "
                    f"in {config['database']}.{config['schema']}"
                )
            ddl = clean_extracted_ddl(row[0], config["database"], config["schema"])
            content = (
                "USE DATABASE {{ snowflake_database }};\n"
                "USE SCHEMA {{ snowflake_schema }};\n\n"
                f"{ddl.rstrip()};\n"
            )
            path = OUTPUT_DIR / f"{requested_table.upper()}.sql"
            path.write_text(content, encoding="utf-8")
            generated.append(path)
            print(f"Generated {path.relative_to(REPO_ROOT)}")
        return generated
    finally:
        conn.close()


def render_sql(path, database, schema):
    sql = path.read_text(encoding="utf-8")
    sql = sql.replace("{{ snowflake_database }}", quote_identifier(database))
    sql = sql.replace("{{ snowflake_schema }}", quote_identifier(schema))
    return sql


def deployment_file_order(paths):
    def sort_key(path):
        name = path.stem.upper()
        if name == "CUSTOMERS":
            return (0, 0, name)
        if name == "ORDERS":
            return (0, 1, name)
        sql = path.read_text(encoding="utf-8").upper()
        if re.search(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:SECURE\s+)?VIEW\b", sql):
            return (2, 0, name)
        return (1, 0, name)

    return sorted(paths, key=sort_key)


def split_sql_statements(sql):
    statements = []
    current = []
    state = "normal"
    i = 0
    while i < len(sql):
        char = sql[i]
        following = sql[i:i + 2]

        if state == "line_comment":
            if char in "\r\n":
                state = "normal"
                current.append(char)
            i += 1
            continue
        if state == "block_comment":
            if following == "*/":
                state = "normal"
                i += 2
            else:
                i += 1
            continue
        if state == "single_quote":
            current.append(char)
            if char == "'" and i + 1 < len(sql) and sql[i + 1] == "'":
                current.append(sql[i + 1])
                i += 2
                continue
            if char == "'":
                state = "normal"
            i += 1
            continue
        if state == "double_quote":
            current.append(char)
            if char == '"' and i + 1 < len(sql) and sql[i + 1] == '"':
                current.append(sql[i + 1])
                i += 2
                continue
            if char == '"':
                state = "normal"
            i += 1
            continue
        if state == "dollar_quote":
            current.append(char)
            if following == "$$":
                current.append("$")
                state = "normal"
                i += 2
                continue
            i += 1
            continue

        if following == "--":
            state = "line_comment"
            i += 2
            continue
        if following == "/*":
            state = "block_comment"
            i += 2
            continue
        if following == "$$":
            current.append(following)
            state = "dollar_quote"
            i += 2
            continue
        if char == "'":
            current.append(char)
            state = "single_quote"
            i += 1
            continue
        if char == '"':
            current.append(char)
            state = "double_quote"
            i += 1
            continue
        if char == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(char)
        i += 1

    statement = "".join(current).strip()
    if statement:
        statements.append(statement)
    return statements


def execute_sql_text(connection, sql):
    cursor = connection.cursor()
    try:
        for statement in split_sql_statements(sql):
            cursor.execute(statement)
            cursor.fetchall()
    finally:
        cursor.close()


def deploy_files(execute):
    config = require_env("TARGET")
    quote_identifier(config["database"])
    quote_identifier(config["schema"])
    sql_files = deployment_file_order(
        path for path in OUTPUT_DIR.glob("*.sql") if path.is_file()
    )
    if not sql_files:
        raise ValueError(f"No prototype SQL files found in {OUTPUT_DIR}")
    for path in sql_files:
        sql = render_sql(path, config["database"], config["schema"])
        print(f"{'[EXECUTE]' if execute else '[DRY-RUN]'} {path.relative_to(REPO_ROOT)}")
        print(sql)
    if not execute:
        return
    conn = connect(config)
    try:
        verify_account(conn, config["account"])
        cur = conn.cursor()
        cur.execute(f"USE DATABASE {quote_identifier(config['database'])}")
        cur.execute(f"USE SCHEMA {quote_identifier(config['database'])}.{quote_identifier(config['schema'])}")
        for path in sql_files:
            sql = render_sql(path, config["database"], config["schema"])
            execute_sql_text(conn, sql)
            print(f"Executed {path.relative_to(REPO_ROOT)}")
    finally:
        conn.close()


def verify_tables(table_names):
    config = require_env("TARGET")
    quote_identifier(config["database"])
    quote_identifier(config["schema"])
    conn = connect(config)
    try:
        verify_account(conn, config["account"])
        cur = conn.cursor()
        cur.execute(
            """
            SELECT TABLE_NAME
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_CATALOG = %s AND TABLE_SCHEMA = %s
            """,
            (config["database"].upper(), config["schema"].upper()),
        )
        existing = {row[0].upper() for row in cur.fetchall()}
        failed = []
        for table in table_names:
            if table.upper() in existing:
                print(f"PASS {table}")
            else:
                print(f"FAIL {table}")
                failed.append(table)
        if failed:
            raise ValueError("Missing expected target tables: " + ", ".join(failed))
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Simple prototype table migration")
    subparsers = parser.add_subparsers(dest="command", required=True)

    extract = subparsers.add_parser("extract")
    extract.add_argument("--tables", required=True)

    deploy = subparsers.add_parser("deploy")
    deploy.add_argument("--execute", action="store_true")

    verify = subparsers.add_parser("verify")
    verify.add_argument("--tables", required=True)

    args = parser.parse_args()
    try:
        if args.command == "extract":
            extract_tables(parse_table_list(args.tables))
        elif args.command == "deploy":
            deploy_files(args.execute)
        elif args.command == "verify":
            verify_tables(parse_table_list(args.tables))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
