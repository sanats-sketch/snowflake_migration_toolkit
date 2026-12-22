from pathlib import Path
import ast
import operator
import re
import unittest
import numpy as np


PROCEDURES = (
    Path(__file__).parents[1] / "scripts" / "ddl" / "procedures"
)


def load_restricted_evaluator():
    procedure = (
        PROCEDURES / "R__VALIDATE_EQUATIONS_ON_DATA.sql"
    ).read_text(encoding="utf-8")
    body = procedure.split("AS '", 1)[1].rsplit("';", 1)[0].replace("''", "'")
    evaluator_source = body[
        body.index("SAFE_FUNCTIONS ="):body.index("def validate_equations_handler")
    ]
    namespace = {"ast": ast, "operator": operator, "np": np}
    exec(evaluator_source, namespace)
    return namespace["evaluate_expression"]


class ProcedureStaticFixTests(unittest.TestCase):
    def test_containment_check_uses_observed_minus_expected(self):
        procedure = (PROCEDURES / "R__SP_COLUMN_DISTINCT_VALUES_TO_CONTAIN_SET.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("v_is_success := (ARRAY_SIZE(v_extra_arr) = 0);", procedure)
        self.assertIn("LET results_json_str STRING := TO_JSON(OBJECT_CONSTRUCT_KEEP_NULL(", procedure)

    def test_distinct_set_procedures_use_structured_json(self):
        for filename in (
            "R__SP_DISTINCT_VALUES_EQUAL_SET_CHECK.sql",
            "R__SP_DISTINCT_VALUES_IN_SET_CHECK.sql",
        ):
            with self.subTest(filename=filename):
                procedure = (PROCEDURES / filename).read_text(encoding="utf-8")
                self.assertIn("LET results_json_str STRING := TO_JSON(OBJECT_CONSTRUCT_KEEP_NULL(", procedure)

    def test_row_count_procedure_inserts_results_without_success_guard(self):
        for filename in (
            "R__SP_TABLE_ROW_COUNT_CHECK.sql",
            "R__SP_TABLE_ROW_COUNT_EQUAL_CHECK.sql",
        ):
            with self.subTest(filename=filename):
                procedure = (PROCEDURES / filename).read_text(encoding="utf-8")
                insert_step = procedure.split(
                    "v_step := ''INSERT_DQ_RESULTS_TABLE'';", 1
                )[1]
                self.assertIn("EXECUTE IMMEDIATE v_sql;", insert_step)
                self.assertNotIn(
                    "IF (v_error_message IS NULL) THEN",
                    insert_step.split("UPDATE DQ_RULE_AUDIT_LOG", 1)[0],
                )

    def test_equation_procedure_has_no_eval_and_samples_in_snowflake(self):
        procedure = (PROCEDURES / "R__VALIDATE_EQUATIONS_ON_DATA.sql").read_text(
            encoding="utf-8"
        )
        self.assertNotRegex(procedure, r"\beval\s*\(")
        self.assertIn(".sample(n=10000, seed=42).to_pandas()", procedure)
        self.assertIn("evaluate_expression(expr_sanitized, eval_context)", procedure)
        self.assertIn("Exponent magnitude exceeds the allowed limit", procedure)
        self.assertIn("Division by zero is not allowed", procedure)
        self.assertIn("RESERVED_NAMES", procedure)

    def test_equation_procedure_python_body_syntax(self):
        procedure = (PROCEDURES / "R__VALIDATE_EQUATIONS_ON_DATA.sql").read_text(
            encoding="utf-8"
        )
        python_body = procedure.split("AS '", 1)[1].rsplit("';", 1)[0].replace("''", "'")
        compile(python_body, "R__VALIDATE_EQUATIONS_ON_DATA.sql", "exec")

    def test_restricted_evaluator_valid_arithmetic_and_numpy_functions(self):
        evaluate = load_restricted_evaluator()
        context = {"x": np.array([1.0, 2.0]), "np": np}
        result = evaluate("x + 2 * 3", context)
        np.testing.assert_array_equal(result, np.array([7.0, 8.0]))
        result = evaluate("np.sqrt(x)", context)
        np.testing.assert_allclose(result, np.sqrt(context["x"]))

    def test_restricted_evaluator_rejects_unsupported_or_malformed_expressions(self):
        evaluate = load_restricted_evaluator()
        context = {"x": np.array([1.0]), "np": np}
        for expression, message in (
            ("np.floor(x)", "Function is not allowlisted"),
            ("__import__('os')", "Only np."),
            ("x +", "Malformed expression"),
        ):
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(ValueError, message):
                    evaluate(expression, context)

    def test_restricted_evaluator_rejects_unsafe_numeric_operations(self):
        evaluate = load_restricted_evaluator()
        context = {"x": np.array([1.0]), "np": np}
        cases = (
            ("x / 0", "Division by zero"),
            ("x ** 1001", "Exponent magnitude"),
            ("np.log(-1)", "Invalid NumPy function operation|NaN or infinity"),
        )
        for expression, message in cases:
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(ValueError, message):
                    evaluate(expression, context)

    def test_restricted_evaluator_expression_limits_and_function_arguments(self):
        evaluate = load_restricted_evaluator()
        context = {"x": np.array([1.0]), "np": np}
        with self.assertRaisesRegex(ValueError, "maximum allowed length"):
            evaluate("x+" + ("1+" * 300) + "1", context)
        with self.assertRaisesRegex(ValueError, "requires at least one argument"):
            evaluate("np.sqrt()", context)

    def test_sanitized_column_name_reserved_and_collision_guards(self):
        procedure = (
            PROCEDURES / "R__VALIDATE_EQUATIONS_ON_DATA.sql"
        ).read_text(encoding="utf-8")
        self.assertIn("RESERVED_NAMES", procedure)
        self.assertIn("sanitize to duplicate identifier", procedure)
        self.assertIn("conflicts with a reserved expression identifier", procedure)

    def test_row_count_outcomes_are_distinguished(self):
        def row_count_result(query_succeeded, observed=None, insert_succeeded=True, minimum=None, maximum=None):
            if not query_succeeded:
                return "EXECUTION_ERROR", "FAILED"
            failed = (
                observed is None
                or (minimum is not None and observed < minimum)
                or (maximum is not None and observed > maximum)
            )
            if not insert_succeeded:
                return "EXECUTION_ERROR", "FAILED"
            return ("FAILED" if failed else "SUCCESS", "COMPLETED")

        self.assertEqual(row_count_result(True, 5, True, 1, 10), ("SUCCESS", "COMPLETED"))
        self.assertEqual(row_count_result(True, 11, True, 1, 10), ("FAILED", "COMPLETED"))
        self.assertEqual(row_count_result(False), ("EXECUTION_ERROR", "FAILED"))
        self.assertEqual(row_count_result(True, 5, False), ("EXECUTION_ERROR", "FAILED"))

    def test_containment_cases(self):
        def contained(observed, expected):
            return set(observed).issubset(set(expected))

        self.assertTrue(contained([1, 2], [1, 2, 3]))
        self.assertFalse(contained([1, 4], [1, 2, 3]))
        self.assertTrue(contained([], [1, 2]))
        self.assertTrue(contained([None], [None]))
        self.assertTrue(contained([1, 1], [1, 2]))

    def test_deployment_workflow_static_safety(self):
        workflow_path = Path(__file__).parents[1] / ".github" / "workflows" / "3_deploy_ddl.yml"
        workflow = workflow_path.read_text(encoding="utf-8")
        self.assertIn("name: 3. Deploy DDL", workflow)
        self.assertIn("set -euo pipefail", workflow)
        self.assertIn("--dry-run", workflow)
        self.assertIn("vars.TARGET_ACCOUNT_1", workflow)
        self.assertNotIn("echo \"$SNOWFLAKE_PASSWORD\"", workflow)
        self.assertNotIn("printenv SNOWFLAKE_PASSWORD", workflow)

    def test_initial_ddl_does_not_define_schemachange_change_history(self):
        ddl = (Path(__file__).parents[1] / "scripts" / "ddl" / "V1.0.0__initial_ddl.sql").read_text(
            encoding="utf-8"
        )
        self.assertNotRegex(ddl, r"CREATE\s+(?:OR\s+REPLACE\s+)?TABLE\s+CHANGE_HISTORY")

    def test_failed_record_view_preserves_curated_source(self):
        view = (Path(__file__).parents[1] / "scripts" / "ddl" / "views" / "R__FAILED_RECORD_ANALYSIS.sql").read_text(
            encoding="utf-8"
        )
        self.assertIn("FROM CURATED.DQ_FAILED_RECORDS", view)


if __name__ == "__main__":
    unittest.main()
