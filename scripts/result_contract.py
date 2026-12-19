#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Result-contract adaptation shared by digitize.py and check_outputs.py.

The platform's case.json is authoritative. This module preserves ordinary
output_contract dictionaries, honours explicit required-result-field lists, and
supports a practical JSON-Schema subset for result.json:
required/properties/type/const/enum/default/additionalProperties.
Case-specific schemas add constraints; platform-level fields are preserved even
when the case schema sets additionalProperties=false.

It deliberately does not invent values for unknown mandatory fields. Callers
must surface pending_fields and a nonzero exit so the executing agent can map
those fields from real case data.
"""
from __future__ import annotations

import copy
import os


# Platform-level fields are additive to a case schema, never removed by it.
PLATFORM_RESULT_FIELDS = {
    "case_id", "output_contract", "status", "sources", "uncertainty", "changes",
    "artifact_errors", "pending_fields",
}


def result_schema(contract):
    """Return a JSON-schema-like result contract, if one is declared."""
    if not isinstance(contract, dict):
        return None
    candidates = [contract]
    for key in ("result_schema", "result_json_schema", "result", "result_json"):
        value = contract.get(key)
        if isinstance(value, dict):
            candidates.append(value)
    for candidate in candidates:
        if isinstance(candidate.get("properties"), dict) and (
                candidate.get("type") == "object" or "required" in candidate
                or "additionalProperties" in candidate):
            return candidate
    return None


def _string_list(value):
    if not isinstance(value, (list, tuple)):
        return []
    return [str(v) for v in value if isinstance(v, (str, int, float))]


def explicit_required_fields(contract):
    if not isinstance(contract, dict):
        return []
    fields = []
    for key in ("required_result_fields", "result_fields_required",
                "mandatory_result_fields", "required_fields", "mandatory_fields"):
        fields += _string_list(contract.get(key))
    for key in ("result", "result_json"):
        nested = contract.get(key)
        if isinstance(nested, dict):
            for subkey in ("required_result_fields", "required_fields", "mandatory_fields"):
                fields += _string_list(nested.get(subkey))
    return list(dict.fromkeys(fields))


def required_files(contract):
    """Extract additional required output paths from common file-list forms."""
    if not isinstance(contract, dict):
        return []
    paths = []
    for key in ("required_files", "required_outputs", "artifacts", "files"):
        value = contract.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    paths.append(item)
                elif isinstance(item, dict):
                    p = item.get("path") or item.get("file") or item.get("filename")
                    if isinstance(p, str):
                        paths.append(p)
        elif isinstance(value, dict):
            for item in value.values():
                if isinstance(item, str) and ("/" in item or "." in os.path.basename(item)):
                    paths.append(item)
                elif isinstance(item, dict):
                    p = item.get("path") or item.get("file") or item.get("filename")
                    if isinstance(p, str):
                        paths.append(p)
    return list(dict.fromkeys(paths))


def _type_ok(value, expected):
    if not isinstance(expected, str):
        return True
    checks = {
        "string": lambda v: isinstance(v, str),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "array": lambda v: isinstance(v, list),
        "object": lambda v: isinstance(v, dict),
        "null": lambda v: v is None,
    }
    return checks.get(expected, lambda v: True)(value)


def _fill_from_contract(result, field, spec, case_json):
    """Fill only values fixed by the contract or present in case.json."""
    if field in result:
        return True
    if isinstance(spec, dict):
        if "const" in spec:
            result[field] = copy.deepcopy(spec["const"])
            return True
        if "default" in spec:
            result[field] = copy.deepcopy(spec["default"])
            return True
    if isinstance(case_json, dict) and field in case_json:
        result[field] = copy.deepcopy(case_json[field])
        return True
    return False


def apply_result_contract(base_result, case_json, out_dir):
    """Project/fill a base result according to case.json; return (result, issues)."""
    case_json = case_json if isinstance(case_json, dict) else {}
    contract = case_json.get("output_contract", {})
    result = copy.deepcopy(base_result)
    issues = []
    pending = []
    schema = result_schema(contract)
    strict = bool(schema and schema.get("additionalProperties") is False)

    if schema:
        properties = schema.get("properties", {})
        required = _string_list(schema.get("required"))
        for field in required:
            if not _fill_from_contract(result, field, properties.get(field), case_json):
                pending.append(field)
        if strict:
            allowed = set(properties) | PLATFORM_RESULT_FIELDS
            result = {k: v for k, v in result.items() if k in allowed}
        result["output_contract"] = copy.deepcopy(contract)
    else:
        # Ordinary file contracts are preserved verbatim; no invented keys are merged in.
        result["output_contract"] = copy.deepcopy(contract) if contract else {
            "data": "data.csv", "figure": "figure.svg", "result": "result.json"}
        for field in explicit_required_fields(contract):
            if not _fill_from_contract(result, field, None, case_json):
                pending.append(field)

    cid = case_json.get("case_id") or case_json.get("id")
    if cid is not None and "case_id" in result:
        result["case_id"] = str(cid)

    if pending:
        issues.append("unresolved mandatory result fields: " + ", ".join(pending))
        if "pending_fields" in result or not strict:
            result["pending_fields"] = pending
        if "status" in result:
            result["status"] = "partial"
        if "status_reason" in result:
            result["status_reason"] = issues[-1]
        if "uncertainty" in result and isinstance(result["uncertainty"], list):
            result["uncertainty"].append({"kind": "contract", "description": issues[-1]})
    if issues:
        result["artifact_errors"] = issues
    for field in ("artifact_errors", "pending_fields"):
        if not result.get(field):
            result.pop(field, None)
    return result, issues


def validate_result_contract(result, case_json, out_dir):
    """Validate required files, mandatory fields and the supported schema subset."""
    case_json = case_json if isinstance(case_json, dict) else {}
    contract = case_json.get("output_contract", {})
    errors = []
    if not isinstance(result, dict):
        return ["result.json must contain a JSON object"]
    schema = result_schema(contract)
    strict = bool(schema and schema.get("additionalProperties") is False)

    cid = case_json.get("case_id") or case_json.get("id")
    if cid is not None and "case_id" in result and str(result.get("case_id")) != str(cid):
        errors.append(f"case_id {result.get('case_id')!r} != case.json {cid!r}")

    if "output_contract" not in result:
        errors.append("result.json missing output_contract")
    elif contract and result["output_contract"] != contract:
        errors.append("result.json output_contract does not preserve case.json output_contract")

    required = explicit_required_fields(contract)
    properties = {}
    if schema:
        required += _string_list(schema.get("required"))
        properties = schema.get("properties", {})
    for field in dict.fromkeys(required):
        if field not in result:
            errors.append(f"mandatory result field '{field}' missing")

    for field, spec in properties.items():
        if field not in result or not isinstance(spec, dict):
            continue
        value = result[field]
        if "type" in spec and not _type_ok(value, spec["type"]):
            errors.append(f"result field '{field}' has wrong type; expected {spec['type']}")
        if "const" in spec and value != spec["const"]:
            errors.append(f"result field '{field}' != contract const {spec['const']!r}")
        if "enum" in spec and value not in spec["enum"]:
            errors.append(f"result field '{field}' not in contract enum")
    if strict:
        allowed = set(properties) | PLATFORM_RESULT_FIELDS
        for field in result:
            if field not in allowed:
                errors.append(f"result field '{field}' forbidden by additionalProperties=false")

    files = ["data.csv", "figure.svg", "result.json"] + required_files(contract)
    for rel in dict.fromkeys(files):
        path = rel if os.path.isabs(rel) else os.path.join(out_dir, rel)
        if not os.path.isfile(path):
            errors.append(f"required output file missing: {rel}")
    return errors
