import importlib.util
from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).parents[1]
SCRIPT = REPO_ROOT / "scripts" / "python" / "prototype_table_migration.py"
spec = importlib.util.spec_from_file_location("prototype_table_migration", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PrototypeTableMigrationTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
