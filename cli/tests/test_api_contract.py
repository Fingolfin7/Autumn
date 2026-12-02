"""Every API call the CLI makes must exist in AutumnWeb's OpenAPI schema.

The client is read as source (no import), so AutumnWeb's CI can run this file
against its own schema with only PyYAML and pytest installed. The schema comes
from AUTUMN_OPENAPI, else a sibling AutumnWeb checkout; without either the test
is skipped locally. Only paths and methods are checked, not request or
response fields.
"""

import ast
import os
import re
from pathlib import Path

import pytest
import yaml

CLIENT = Path(__file__).resolve().parents[1] / "autumn_cli" / "api_client.py"
SIBLING_SCHEMA = Path(__file__).resolve().parents[3] / "AutumnWeb" / "openapi-v2.yaml"
METHODS = {"get", "post", "put", "patch", "delete"}


def _schema_path():
    configured = os.environ.get("AUTUMN_OPENAPI")
    if configured:
        return Path(configured)  # Set in CI: a missing file must fail, not skip.
    if SIBLING_SCHEMA.exists():
        return SIBLING_SCHEMA
    pytest.skip("Set AUTUMN_OPENAPI to AutumnWeb's openapi-v2.yaml to run this test.")


def _template(node):
    """'/api/v2/x/' or f'/api/v2/x/{id}' -> '/api/v2/x/{}'; anything else -> None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) else "{}" for part in node.values
        )
    return None


def _client_calls():
    calls, unresolved = [], []
    for node in ast.walk(ast.parse(CLIENT.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr == "_request" and len(node.args) >= 2:
            method = node.args[0].value if isinstance(node.args[0], ast.Constant) else None
            endpoint = node.args[1]
        elif node.func.attr == "_delete_no_content" and node.args:
            method, endpoint = "DELETE", node.args[0]
        else:
            continue
        path = _template(endpoint)
        if method and path:
            calls.append((node.lineno, method, path))
        else:
            unresolved.append(f"line {node.lineno}: {ast.unparse(node)}")
    return calls, unresolved


def test_every_client_call_is_in_the_schema():
    schema = yaml.safe_load(_schema_path().read_text(encoding="utf-8"))
    operations = {
        (method.upper(), re.sub(r"\{[^}]+\}", "{}", path))
        for path, item in schema["paths"].items()
        for method in item
        if method in METHODS
    }
    calls, unresolved = _client_calls()

    assert len(calls) > 50, "Found too few API calls; has the client's request helper changed?"
    assert not unresolved, "Use a literal method and path so they can be checked:\n" + "\n".join(unresolved)
    missing = [f"line {line}: {method} {path}" for line, method, path in calls if (method, path) not in operations]
    assert not missing, "Not in AutumnWeb's openapi-v2.yaml:\n" + "\n".join(missing)
