import importlib.util
from pathlib import Path
import re
import tempfile
import unittest


REPO_ROOT = Path(__file__).parents[1]
SCRIPT = REPO_ROOT / "scripts" / "python" / "prototype_table_migration.py"
spec = importlib.util.spec_from_file_location("prototype_table_migration", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

DATA_SCRIPT = REPO_ROOT / "scripts" / "python" / "migrate_prototype_data.py"
data_spec = importlib.util.spec_from_file_location(
    "migrate_prototype_data",
    DATA_SCRIPT,
)
data_module = importlib.util.module_from_spec(data_spec)
data_spec.loader.exec_module(data_module)


class PrototypeTableMigrationTests(unittest.TestCase):
    def test_data_migration_workflow_is_manual_and_has_review_mode(self):
        workflow = (
            REPO_ROOT
            / ".github"
            / "workflows"
            / "6_prototype_data_migration.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("- dry-run", workflow)
        self.assertIn("- execute", workflow)
        self.assertIn("migrate_prototype_data.py --execute", workflow)
        self.assertNotIn("push:", workflow)

    def test_data_migration_tables_use_explicit_columns(self):
        self.assertEqual(
            data_module.TABLE_COLUMNS["CUSTOMERS"],
            [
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
        )
        self.assertEqual(
            data_module.TABLE_COLUMNS["ORDERS"],
            [
                "ORDER_ID",
                "CUSTOMER_ID",
                "ORDER_DATE",
                "ORDER_AMOUNT",
                "ORDER_STATUS",
            ],
        )

    def test_source_fetch_sql_is_read_only(self):
        class FakeCursor:
            def __init__(self):
                self.statements = []
                self.closed = False

            def execute(self, statement):
                self.statements.append(statement)

            def fetchall(self):
                return [("source-row",)]

            def close(self):
                self.closed = True

        class FakeConnection:
            def __init__(self):
                self.cursor_instance = FakeCursor()

            def cursor(self):
                return self.cursor_instance

        connection = FakeConnection()
        rows = data_module.fetch_source_rows(
            connection,
            "SOURCE_DB",
            "SOURCE_SCHEMA",
            "CUSTOMERS",
            ["CUSTOMER_ID"],
        )

        self.assertEqual(rows, [("source-row",)])
        self.assertEqual(len(connection.cursor_instance.statements), 1)
        source_sql = connection.cursor_instance.statements[0].upper()
        self.assertRegex(source_sql, r"^\s*SELECT\b")
        self.assertNotRegex(
            source_sql,
            r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|MERGE)\b",
        )

    def test_target_migration_has_no_truncate(self):
        script_sql = DATA_SCRIPT.read_text(encoding="utf-8").upper()
        self.assertNotRegex(script_sql, r"\bTRUNCATE\s+(TABLE\s+)?")

    def test_target_full_refresh_uses_transaction(self):
        class FakeCursor:
            def __init__(self):
                self.statements = []
                self.executemany_calls = []
                self.closed = False

            def execute(self, statement):
                self.statements.append(statement)

            def executemany(self, statement, rows):
                self.executemany_calls.append((statement, rows))

            def close(self):
                self.closed = True

        class FakeConnection:
            def __init__(self):
                self.cursor_instance = FakeCursor()

            def cursor(self):
                return self.cursor_instance

        connection = FakeConnection()
        data_module.insert_target_rows(
            connection,
            "TARGET_DB",
            "TARGET_SCHEMA",
            "CUSTOMERS",
            ["CUSTOMER_ID"],
            [(1,), (2,)],
        )

        statements = connection.cursor_instance.statements
        self.assertEqual(statements[0], "BEGIN")
        self.assertIn("DELETE FROM", statements[1])
        self.assertEqual(statements[-1], "COMMIT")
        self.assertEqual(len(connection.cursor_instance.executemany_calls), 1)

    def test_workflow_default_and_configurable_table_input(self):
        workflow = (
            REPO_ROOT
            / ".github"
            / "workflows"
            / "5_prototype_table_migration.yml"
        ).read_text(encoding="utf-8")
        self.assertIn(
            'description: "Extract/verify: 1-3 existing comma-separated Source table names"',
            workflow,
        )
        self.assertIn(
            'default: "CUSTOMERS, ORDERS, ACTIVE_CUSTOMERS"',
            workflow,
        )
        self.assertRegex(
            workflow,
            re.compile(
                r"tables:\s*\n"
                r'\s+description: "Extract/verify: 1-3 existing comma-separated Source table names"\s*\n'
                r"\s+required: true\s*\n"
                r'\s+default: "CUSTOMERS, ORDERS, ACTIVE_CUSTOMERS"',
            ),
        )

    def test_parse_table_list_limit_and_validation(self):
        self.assertEqual(
            module.parse_table_list("TABLE_A, TABLE_B"),
            ["TABLE_A", "TABLE_B"],
        )
        with self.assertRaises(ValueError):
            module.parse_table_list("TABLE-A")
        with self.assertRaises(ValueError):
            module.parse_table_list("A,B,C,D")

    def test_clean_extracted_ddl_uses_if_not_exists(self):
        ddl = 'create or replace table "DB"."SCHEMA"."TABLE_A" ("ID" NUMBER)'
        cleaned = module.clean_extracted_ddl(ddl, "DB", "SCHEMA")
        self.assertIn("CREATE TABLE IF NOT EXISTS", cleaned.upper())
        self.assertNotIn("CREATE OR REPLACE TABLE", cleaned.upper())

    def test_render_sql_replaces_target_placeholders(self):
        sample = REPO_ROOT / "prototype_ddl" / "samples" / "PROTOTYPE_CUSTOMERS.sql"
        rendered = module.render_sql(sample, "TARGET_DB", "TARGET_SCHEMA")
        self.assertIn('USE DATABASE "TARGET_DB"', rendered)
        self.assertIn('USE SCHEMA "TARGET_SCHEMA"', rendered)

    def test_sample_files_use_if_not_exists_and_no_drop(self):
        samples = sorted((REPO_ROOT / "prototype_ddl" / "samples").glob("*.sql"))
        self.assertEqual(len(samples), 3)
        for sample in samples:
            sql = sample.read_text(encoding="utf-8").upper()
            self.assertIn("CREATE TABLE IF NOT EXISTS", sql)
            self.assertNotRegex(sql, r"\b(DROP|DELETE|TRUNCATE)\b")

    def test_available_table_discovery(self):
        class FakeCursor:
            def execute(self, sql, params):
                self.sql = sql
                self.params = params

            def fetchall(self):
                return [("ORDERS",), ("CUSTOMERS",)]

        cursor = FakeCursor()
        tables = module.discover_available_tables(
            cursor, "SNOWFLAKE_LEARNING_DB", "PRACTICE"
        )
        self.assertEqual(tables, ["CUSTOMERS", "ORDERS"])
        self.assertIn("INFORMATION_SCHEMA.TABLES", cursor.sql)
        self.assertEqual(
            cursor.params,
            ("SNOWFLAKE_LEARNING_DB", "PRACTICE"),
        )

    def test_missing_table_error_lists_available_tables(self):
        with self.assertRaisesRegex(
            ValueError,
            r"Requested source table\(s\) not found in DB.SCHEMA: MISSING"
            r".*Available tables: CUSTOMERS, ORDERS",
        ):
            module.validate_requested_tables(
                ["MISSING"],
                ["CUSTOMERS", "ORDERS"],
                "DB",
                "SCHEMA",
            )

    def test_deployment_order_deploys_base_tables_before_views(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, sql in (
                ("ACTIVE_CUSTOMERS.sql", "CREATE VIEW ACTIVE_CUSTOMERS AS SELECT * FROM CUSTOMERS"),
                ("ORDERS.sql", "CREATE TABLE IF NOT EXISTS ORDERS (ID NUMBER)"),
                ("CUSTOMERS.sql", "CREATE TABLE IF NOT EXISTS CUSTOMERS (ID NUMBER)"),
            ):
                (root / name).write_text(sql, encoding="utf-8")

            ordered = module.deployment_file_order(
                path for path in root.glob("*.sql") if path.is_file()
            )

            self.assertEqual(
                [path.name for path in ordered],
                ["CUSTOMERS.sql", "ORDERS.sql", "ACTIVE_CUSTOMERS.sql"],
            )

    def test_split_sql_statements_ignores_empty_and_trailing_statements(self):
        sql = """
        -- extracted comment
        USE DATABASE "DB";;
        /* another comment */ USE SCHEMA "DB"."SCHEMA";;
        CREATE TABLE T (VALUE VARCHAR DEFAULT 'a;b');;
        """
        self.assertEqual(
            module.split_sql_statements(sql),
            [
                'USE DATABASE "DB"',
                'USE SCHEMA "DB"."SCHEMA"',
                "CREATE TABLE T (VALUE VARCHAR DEFAULT 'a;b')",
            ],
        )

    def test_execute_sql_text_executes_statements_in_order(self):
        class FakeCursor:
            def __init__(self):
                self.statements = []
                self.fetchall_called = []
                self.closed = False

            def execute(self, statement):
                self.statements.append(statement)

            def fetchall(self):
                self.fetchall_called.append(len(self.statements))

            def close(self):
                self.closed = True

        class FakeConnection:
            def __init__(self):
                self.cursor_instance = FakeCursor()

            def cursor(self):
                return self.cursor_instance

        connection = FakeConnection()
        module.execute_sql_text(
            connection,
            'USE DATABASE "DB"; USE SCHEMA "DB"."SCHEMA"; CREATE VIEW V AS SELECT 1;;',
        )
        self.assertEqual(
            connection.cursor_instance.statements,
            [
                'USE DATABASE "DB"',
                'USE SCHEMA "DB"."SCHEMA"',
                "CREATE VIEW V AS SELECT 1",
            ],
        )
        self.assertTrue(connection.cursor_instance.closed)


if __name__ == "__main__":
    unittest.main()
