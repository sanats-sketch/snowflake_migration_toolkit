USE DATABASE {{ snowflake_database }};

USE SCHEMA {{ snowflake_schema }};

CREATE OR REPLACE PROCEDURE "VALIDATE_EQUATIONS_ON_DATA"("P_TABLE_NAME" VARCHAR, "P_EQUATIONS" VARCHAR, "P_TOLERANCE" FLOAT)
RETURNS VARCHAR
LANGUAGE PYTHON
RUNTIME_VERSION = '3.11'
PACKAGES = ('pandas', 'numpy', 'snowflake-snowpark-python')
HANDLER = 'validate_equations_handler'
EXECUTE AS CALLER
AS '
import snowflake.snowpark as sp
from snowflake.snowpark import Session
import pandas as pd
import numpy as np
import json
import re
import ast
import operator

SAFE_FUNCTIONS = {''abs'', ''sqrt'', ''log'', ''log10'', ''exp'', ''sin'', ''cos'', ''tan''}
RESERVED_NAMES = {''np''} | SAFE_FUNCTIONS
MAX_EXPRESSION_LENGTH = 256
MAX_AST_NODES = 64
MAX_FUNCTION_ARGS = 8

def evaluate_expression(expression, context):
    if not isinstance(expression, str) or not expression.strip():
        raise ValueError(''Expression must be a non-empty string'')
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise ValueError(''Expression exceeds the maximum allowed length'')
    try:
        tree = ast.parse(expression, mode=''eval'')
    except (SyntaxError, ValueError) as exc:
        raise ValueError(''Malformed expression'') from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
        raise ValueError(''Expression exceeds the maximum allowed complexity'')

    def ensure_finite(result):
        array = np.asarray(result)
        if np.issubdtype(array.dtype, np.number) and not np.all(np.isfinite(array)):
            raise ValueError(''Expression produced NaN or infinity'')
        return result

    def evaluate(node):
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)):
                return node.value
            raise ValueError(''Only numeric constants are allowed'')
        if isinstance(node, ast.Name):
            if node.id not in context:
                raise ValueError(f''Unknown identifier: {node.id}'')
            return context[node.id]
        if isinstance(node, ast.BinOp):
            operations = {
                ast.Add: operator.add,
                ast.Sub: operator.sub,
                ast.Mult: operator.mul,
            }
            left = evaluate(node.left)
            right = evaluate(node.right)
            if isinstance(node.op, ast.Div):
                right_array = np.asarray(right)
                if np.any(right_array == 0):
                    raise ValueError(''Division by zero is not allowed'')
                with np.errstate(divide=''raise'', invalid=''raise'', over=''raise''):
                    try:
                        result = np.divide(left, right)
                    except (FloatingPointError, ZeroDivisionError) as exc:
                        raise ValueError(''Invalid division operation'') from exc
                return ensure_finite(result)
            if isinstance(node.op, ast.Pow):
                exponent_array = np.asarray(right)
                if np.issubdtype(exponent_array.dtype, np.number) and np.any(np.abs(exponent_array) > 1000):
                    raise ValueError(''Exponent magnitude exceeds the allowed limit'')
                with np.errstate(over=''raise'', invalid=''raise'', divide=''raise''):
                    try:
                        result = np.power(left, right)
                    except (FloatingPointError, ZeroDivisionError) as exc:
                        raise ValueError(''Invalid exponentiation operation'') from exc
                return ensure_finite(result)
            operation = operations.get(type(node.op))
            if operation is None:
                raise ValueError(''Unsupported binary operator'')
            with np.errstate(over=''raise'', invalid=''raise'', divide=''raise''):
                try:
                    result = operation(left, right)
                except (FloatingPointError, ZeroDivisionError) as exc:
                    raise ValueError(''Invalid arithmetic operation'') from exc
            return ensure_finite(result)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Attribute) or not isinstance(node.func.value, ast.Name):
                raise ValueError(''Only np.<function>() calls are allowed'')
            if node.func.value.id != ''np'' or node.func.attr not in SAFE_FUNCTIONS:
                raise ValueError(''Function is not allowlisted'')
            if node.keywords:
                raise ValueError(''Keyword arguments are not allowed'')
            if len(node.args) > MAX_FUNCTION_ARGS:
                raise ValueError(''Too many function arguments'')
            if not node.args:
                raise ValueError(''NumPy function requires at least one argument'')
            function = getattr(np, node.func.attr)
            with np.errstate(over=''raise'', invalid=''raise'', divide=''raise''):
                try:
                    result = function(*[evaluate(arg) for arg in node.args])
                except (FloatingPointError, ZeroDivisionError, TypeError, ValueError) as exc:
                    raise ValueError(''Invalid NumPy function operation'') from exc
            return ensure_finite(result)
        raise ValueError(''Unsupported expression element'')

    return evaluate(tree)

def validate_equations_handler(session: Session, p_table_name: str, p_equations: str, p_tolerance: float):
    """
    Validate mathematical equations against sample data.
    This mirrors the validate_equation_on_data() function from numerical_relationships.py
    """
    try:
        print(f"Sampling data from {p_table_name} for equation validation")

        # Approximate, reproducible 10,000-row validation sample. Seed support
        # depends on the deployed Snowpark runtime; this is not full-table validation.
        df = session.table(p_table_name).sample(n=10000, seed=42).to_pandas()

        if df.empty:
            return json.dumps({"validated_equations": [], "error": "Dataset is empty"})

        df_sample = df
        print(f"Using Snowflake sample of {len(df_sample)} rows for validation")

        # Parse input JSON
        try:
            equations_list = json.loads(p_equations)
        except:
            return json.dumps({"validated_equations": [], "error": "Failed to parse equations JSON"})

        validation_results = []

        # Validate each equation (logic from original Python function)
        for equation in equations_list:
            try:
                print(f"Validating equation: {equation}")

                # Parse equation: "target = expression"
                if "=" not in equation:
                    validation_results.append({
                        "equation": equation,
                        "valid": False,
                        "satisfaction_rate": 0.0,
                        "total_records": 0,
                        "satisfied_records": 0,
                        "error_message": "Invalid equation format (no equals sign)"
                    })
                    continue

                parts = equation.split("=", 1)
                if len(parts) < 2:
                    validation_results.append({
                        "equation": equation,
                        "valid": False,
                        "satisfaction_rate": 0.0,
                        "total_records": 0,
                        "satisfied_records": 0,
                        "error_message": "Invalid equation format"
                    })
                    continue

                target_col = parts[0].strip()
                expression = parts[1].strip()

                # Check if target column exists
                if target_col not in df_sample.columns:
                    validation_results.append({
                        "equation": equation,
                        "valid": False,
                        "satisfaction_rate": 0.0,
                        "total_records": len(df_sample),
                        "satisfied_records": 0,
                        "error_message": f"Target column ''{target_col}'' not found"
                    })
                    continue

                # Remove NaN values
                needed_cols = {target_col}

                # find referenced columns from the expression
                tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", expression)
                for t in tokens:
                    if t in df_sample.columns:
                        needed_cols.add(t)

                clean_df = df_sample.dropna(subset=list(needed_cols))

                if clean_df.empty:
                    validation_results.append({
                        "equation": equation,
                        "valid": False,
                        "satisfaction_rate": 0.0,
                        "total_records": len(df_sample),
                        "satisfied_records": 0,
                        "error_message": "No valid records (all NaN)"
                    })
                    continue

                # Build column mapping and evaluation context
                col_mapping = {}
                eval_context = {"np": np}
                used_safe_names = set()

                for col in clean_df.columns:
                    # Create safe column name
                    safe_name = "".join(c if c.isalnum() or c == "_" else "_" for c in col)
                    if safe_name and safe_name[0].isdigit():
                        safe_name = "_" + safe_name
                    if safe_name in RESERVED_NAMES:
                        raise ValueError(f"Column name conflicts with a reserved expression identifier: {safe_name}")
                    if safe_name in used_safe_names:
                        raise ValueError(f"Column names sanitize to duplicate identifier: {safe_name}")
                    used_safe_names.add(safe_name)
                    col_mapping[col] = safe_name
                    eval_context[safe_name] = clean_df[col].values

                print(f"Column mapping: {col_mapping}")

                # Sanitize expression by replacing column names with safe names
                expr_sanitized = expression
                for orig_col, safe_name in col_mapping.items():
                    expr_sanitized = re.sub(
                        r"(?<![A-Za-z0-9_])" + re.escape(orig_col) + r"(?![A-Za-z0-9_])",
                        safe_name,
                        expr_sanitized
                    )

                print(f"Sanitized expression: {expr_sanitized}")

                # Evaluate with a restricted expression parser.
                try:
                    predicted_values = evaluate_expression(expr_sanitized, eval_context)
                except Exception as e:
                    validation_results.append({
                        "equation": equation,
                        "valid": False,
                        "satisfaction_rate": 0.0,
                        "total_records": len(clean_df),
                        "satisfied_records": 0,
                        "error_message": f"Expression evaluation error: {str(e)}"
                    })
                    continue

                # Convert predicted values to numpy array
                if isinstance(predicted_values, np.ndarray):
                    predicted = predicted_values
                elif isinstance(predicted_values, pd.Series):
                    predicted = predicted_values.values
                else:
                    predicted = np.array([predicted_values] * len(clean_df))

                # Get actual values
                actual = clean_df[target_col].values

                # Handle shape mismatch
                if predicted.shape != actual.shape:
                    try:
                        predicted = np.broadcast_to(predicted, actual.shape)
                    except:
                        validation_results.append({
                            "equation": equation,
                            "valid": False,
                            "satisfaction_rate": 0.0,
                            "total_records": len(clean_df),
                            "satisfied_records": 0,
                            "error_message": "Expression result shape mismatch"
                        })
                        continue

                # Convert to float for comparison
                actual_float = np.array(actual, dtype=float)
                predicted_float = np.array(predicted, dtype=float)

                # Calculate threshold tolerance
                threshold = p_tolerance * np.abs(actual_float)
                threshold = np.maximum(threshold, 1e-6)

                # Check satisfaction
                satisfied = np.abs(actual_float - predicted_float) <= threshold
                satisfaction_rate = (satisfied.sum() / len(satisfied)) * 100 if len(satisfied) > 0 else 0
                is_valid = satisfaction_rate >= 90.0

                validation_results.append({
                    "equation": equation,
                    "valid": bool(is_valid),
                    "satisfaction_rate": float(round(satisfaction_rate, 2)),
                    "total_records": int(len(clean_df)),
                    "satisfied_records": int(satisfied.sum()),
                    "error_message": None if is_valid else f"Only {satisfaction_rate:.2f}% records satisfy the equation"
                })

                print(f"Validation result: {satisfaction_rate:.2f}% satisfaction, Valid: {is_valid}")

            except Exception as e:
                print(f"Error validating equation: {str(e)}")
                validation_results.append({
                    "equation": equation,
                    "valid": False,
                    "satisfaction_rate": 0.0,
                    "total_records": 0,
                    "satisfied_records": 0,
                    "error_message": f"Validation error: {str(e)}"
                })

        result = {
            "validated_equations": validation_results,
            "total_validated": len(equations_list),
            "tolerance_used": p_tolerance
        }

        return json.dumps(result)

    except Exception as e:
        error_msg = f"Error in validate_equations: {str(e)}"
        print(error_msg)
        return json.dumps({"validated_equations": [], "error": error_msg})
';
