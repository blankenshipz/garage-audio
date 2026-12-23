"""Strict validator for the JSON Schema subset used by the tool input schemas (stdlib only)."""
import math
import re

from .errors import OpsError

SAFE_INTEGER = 2 ** 53  # a larger integer changes when a JSON reader stores it as a double
MAX_ITEMS = 10 ** 6     # when the schema sets no maxItems


def _fail(path, message, **details):
    raise OpsError('invalid_argument', f"{path or 'arguments'}: {message}", **details)


def _key(value):
    """A hashable key; two values have the same key exactly when they are equal as JSON."""
    if value is None:
        return ('null',)
    if isinstance(value, bool):
        return ('boolean', value)
    if isinstance(value, (int, float)):
        return ('number', 'nan' if value != value else value)
    if isinstance(value, str):
        return ('string', value)
    if isinstance(value, list):
        return ('array', tuple(map(_key, value)))
    if isinstance(value, dict):
        return ('object', frozenset((_key(k), _key(v)) for k, v in value.items()))
    return (type(value), repr(value))


def _is_one_of(value, options):
    try:
        key = _key(value)
    except RecursionError:
        return False  # nested far deeper than any schema value
    return any(key == _key(option) for option in options)


def _unique(value, path):
    try:
        return len(set(map(_key, value))) == len(value)
    except RecursionError:
        _fail(path, 'is nested too deeply')


def validate(schema, value, path=''):
    kind = schema.get('type')
    if 'enum' in schema and not _is_one_of(value, schema['enum']):
        _fail(path, f"must be one of {schema['enum']}")
    if kind == 'object':
        if not isinstance(value, dict):
            _fail(path, 'must be an object')
        props = schema.get('properties', {})
        for key in schema.get('required', []):
            if key not in value:
                _fail(f'{path}.{key}'.lstrip('.'), 'is required')
        if schema.get('additionalProperties', True) is False:
            extra = sorted(set(value) - set(props), key=str)
            if extra:
                _fail(path, f'unknown field(s) {extra}')
        if schema.get('minProperties') and len(value) < schema['minProperties']:
            _fail(path, f"needs at least {schema['minProperties']} field(s)")
        for key, item in value.items():
            if key in props:
                validate(props[key], item, f'{path}.{key}'.lstrip('.'))
    elif kind == 'array':
        if not isinstance(value, list):
            _fail(path, 'must be an array')
        low, high = schema.get('minItems', 0), schema.get('maxItems', MAX_ITEMS)
        if len(value) < low and 'maxItems' not in schema:
            _fail(path, f'must have at least {low} items')
        if not low <= len(value) <= high:
            _fail(path, f'must have {low}-{high} items')
        if schema.get('uniqueItems') and not _unique(value, path):
            _fail(path, 'items must be unique')
        for i, item in enumerate(value):
            validate(schema.get('items', {}), item, f'{path}[{i}]')
    elif kind == 'string':
        if not isinstance(value, str):
            _fail(path, 'must be a string')
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', 10 ** 7):
            _fail(path, f"length must be {schema.get('minLength', 0)}-{schema.get('maxLength')}")
        if 'pattern' in schema and not re.fullmatch(schema['pattern'], value):
            _fail(path, 'has an invalid format')
        if '\x00' in value:
            _fail(path, 'must not contain NUL')
        try:
            value.encode()
        except UnicodeEncodeError:
            _fail(path, 'must not contain a lone surrogate')
    elif kind in ('number', 'integer'):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (kind == 'integer' and not isinstance(value, int)):
            _fail(path, f'must be a{"n integer" if kind == "integer" else " number"}')
        if isinstance(value, int):  # never math.isfinite: it overflows on a large integer
            if not -SAFE_INTEGER <= value <= SAFE_INTEGER:
                _fail(path, 'must be a safe integer')
        elif not math.isfinite(value):
            _fail(path, 'must be finite')
        if 'minimum' in schema and value < schema['minimum']:
            _fail(path, f"must be >= {schema['minimum']}", minimum=schema['minimum'])
        if 'maximum' in schema and value > schema['maximum']:
            _fail(path, f"must be <= {schema['maximum']}", maximum=schema['maximum'])
    elif kind == 'boolean':
        if not isinstance(value, bool):
            _fail(path, 'must be true or false')
    return value
