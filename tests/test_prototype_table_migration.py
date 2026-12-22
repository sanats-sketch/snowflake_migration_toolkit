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


class PrototypeTableMigrationTests(unittest.TestCase):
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

    def test_execute_sql_text_uses_connection_execute_string(self):
        class FakeStatementCursor:
            def __init__(self):
                self.fetchall_called = False

            def fetchall(self):
                self.fetchall_called = True
                return []

        statement_cursors = [FakeStatementCursor(), FakeStatementCursor()]

        class FakeConnection:
            def __init__(self):
                self.sql = None

            def execute_string(self, sql):
                self.sql = sql
                return statement_cursors

        connection = FakeConnection()
        sql = 'USE DATABASE "DB"; USE SCHEMA "DB"."SCHEMA"; CREATE TABLE T (ID NUMBER);'
        module.execute_sql_text(connection, sql)
        self.assertEqual(connection.sql, sql)
        self.assertTrue(all(cursor.fetchall_called for cursor in statement_cursors))


if __name__ == "__main__":
    unittest.main()
