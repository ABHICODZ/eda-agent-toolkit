"""Minimal JSON-Schema subset validator (stdlib only).

Supports: type (a name or a list of names), enum, minimum, maximum, minLength, required,
properties, additionalProperties (False), items. Enough to validate LLM tool-call arguments.
An unknown type name in a schema is a programming error and raises ValueError.
"""

_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
}


def _is_type(value, t):
    if t not in _TYPES:
        raise ValueError(f"unknown schema type: {t!r}")
    if t in ("integer", "number") and isinstance(value, bool):
        return False  # bool is an int subclass in Python; reject it
    if t == "integer" and isinstance(value, float):
        return value.is_integer()  # JSON Schema: 2.0 is a valid integer
    return isinstance(value, _TYPES[t])


def validate(value, schema, path="$"):
    """Return a list of human-readable error strings (empty list = valid)."""
    errors = []
    t = schema.get("type")
    if t:
        names = t if isinstance(t, list) else [t]
        if not any(_is_type(value, n) for n in names):
            return [f"{path}: expected {' or '.join(names)}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
    if isinstance(value, str) and "minLength" in schema and len(value) < schema["minLength"]:
        errors.append(f"{path}: shorter than minLength {schema['minLength']}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required field '{key}'")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(f"{path}: unexpected field '{key}'")
        for key, sub in props.items():
            if key in value:
                errors.extend(validate(value[key], sub, f"{path}.{key}"))
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors.extend(validate(item, schema["items"], f"{path}[{i}]"))
    return errors
