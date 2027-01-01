import json
from pathlib import Path

import jsonschema
import pytest

from renderbench.models import SCHEMAS, SchemaVersionError, check_document, json_schema

FIXTURES = Path(__file__).parent.parent / "fixtures"


@pytest.mark.parametrize("kind", sorted(SCHEMAS))
def test_schema_is_valid_json_schema(kind):
    schema = json_schema(kind)
    jsonschema.Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("kind", sorted(SCHEMAS))
def test_example_documents_validate(kind):
    doc = json.loads((FIXTURES / f"{kind}-example.json").read_text("utf-8"))
    jsonschema.validate(doc, json_schema(kind))
    check_document(doc, kind)


def test_paid_manifest_without_budget_fails_schema():
    doc = json.loads((FIXTURES / "manifest-example.json").read_text("utf-8"))
    doc["limits"]["budget_usd"] = None
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(doc, json_schema("manifest"))


def test_manifest_rejects_full_paths():
    doc = json.loads((FIXTURES / "manifest-example.json").read_text("utf-8"))
    doc["input"]["filename"] = "/Users/someone/product.blend"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(doc, json_schema("manifest"))


def test_money_is_never_a_float():
    doc = json.loads((FIXTURES / "result-example.json").read_text("utf-8"))
    doc["cost_total"]["amount_usd"] = 0.0312
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(doc, json_schema("result"))


def test_version_rules():
    check_document({"schema": "renderbench/result", "schema_version": "1.7"}, "result")
    with pytest.raises(SchemaVersionError):
        check_document({"schema": "renderbench/result", "schema_version": "2.0"}, "result")
    with pytest.raises(SchemaVersionError):
        check_document({"schema": "renderbench/manifest", "schema_version": "1.0"}, "result")
    with pytest.raises(SchemaVersionError):
        check_document({"schema": "renderbench/result", "schema_version": "1"}, "result")
