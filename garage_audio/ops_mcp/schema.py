"""Strict validator for the JSON Schema subset used by the tool input schemas (stdlib only).

``validate`` checks a value. ``check_schema`` checks a schema: it refuses anything ``validate``
would not enforce. Some rules are stricter than JSON Schema (Draft 2020-12): 1.0 is not an integer,
an integer beyond 2**53, a number that is not finite, NUL and a lone surrogate are refused, a pattern
must match the whole string, and lengths and nesting are limited. ``StricterThanSchema`` marks those.
"""
import math
import re

from .errors import OpsError

SAFE_INTEGER = 2 ** 53  # a larger integer changes when a JSON reader stores it as a double
MAX_ITEMS = 10 ** 6     # when the schema sets no maxItems
MAX_DEPTH = 100         # levels below the top, of a value or a schema; far below Python's recursion limit
# How a value of each type is recognized, and the refusal when it is not one.
TYPES = {
    'object': (lambda v: isinstance(v, dict), 'must be an object'),
    'array': (lambda v: isinstance(v, list), 'must be an array'),
    'string': (lambda v: isinstance(v, str), 'must be a string'),
    'integer': (lambda v: isinstance(v, int) and not isinstance(v, bool), 'must be an integer'),
    'number': (lambda v: isinstance(v, (int, float)) and not isinstance(v, bool), 'must be a number'),
    'boolean': (lambda v: isinstance(v, bool), 'must be true or false'),
    'null': (lambda v: v is None, 'must be null'),
}
BRANCHES = ('anyOf', 'oneOf', 'allOf')
COUNTS = (('minLength', 'maxLength'), ('minItems', 'maxItems'), ('minProperties', 'maxProperties'))
BOUNDS = ('minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum')
METADATA = ('description', 'title')
KEYWORDS = frozenset({'type', 'enum', 'const', 'properties', 'required', 'additionalProperties', 'items',
                      'uniqueItems', 'pattern', *BRANCHES, *BOUNDS, *METADATA,
                      *(name for pair in COUNTS for name in pair)})


def _number(value):
    return TYPES['number'][0](value) and (isinstance(value, int) or math.isfinite(value))


def _count(value):
    return TYPES['integer'][0](value) and value >= 0


def _types(value):
    kinds = value if isinstance(value, list) else [value]
    return bool(kinds) and all(isinstance(kind, str) and kind in TYPES for kind in kinds)


def _pattern_error(pattern):
    """Why the pattern does not compile, or None. ``re`` caches the ones that do."""
    try:
        re.compile(pattern)
    except (re.error, ValueError, OverflowError, RecursionError) as error:
        return error
    return None


# What ``validate`` needs the value of each keyword to be. Metadata and const may be anything.
WELL_FORMED = {
    'type': _types,
    'enum': lambda v: isinstance(v, list),
    'properties': lambda v: isinstance(v, dict),
    'required': lambda v: isinstance(v, list) and all(isinstance(name, str) for name in v),
    'pattern': lambda v: isinstance(v, str) and _pattern_error(v) is None,
    **dict.fromkeys(('additionalProperties', 'uniqueItems'), lambda v: isinstance(v, bool)),
    **dict.fromkeys(BRANCHES, lambda v: isinstance(v, list) and bool(v)),
    **dict.fromkeys(BOUNDS, _number),
    **dict.fromkeys((name for pair in COUNTS for name in pair), _count),
}


class _TooDeep(Exception):
    """``_key`` met more than MAX_DEPTH levels."""


class UnsupportedSchema(OpsError):
    """The schema, not the value, is at fault, so no branch of anyOf or oneOf may hide it."""

    def __init__(self, path, message):
        super().__init__('invalid_argument', f"{path or 'arguments'}: {message}")


class StricterThanSchema(OpsError):
    """Refused by a rule of this module; JSON Schema might accept the value. oneOf must not read that as
    "this branch does not match", or it would accept a value that JSON Schema matches twice."""


def _fail(path, message, refusal=OpsError, **details):
    raise refusal('invalid_argument', f"{path or 'arguments'}: {message}", **details)


def _key(value, depth=0):
    """A hashable key; two values have the same key exactly when they are equal as JSON."""
    if depth > MAX_DEPTH:
        raise _TooDeep
    if value is None:
        return ('null',)
    if isinstance(value, bool):
        return ('boolean', value)
    if isinstance(value, (int, float)):
        return ('number', 'nan' if value != value else value)
    if isinstance(value, str):
        return ('string', value)
    if isinstance(value, list):
        return ('array', tuple([_key(item, depth + 1) for item in value]))
    if isinstance(value, dict):
        return ('object', frozenset([(_key(k), _key(v, depth + 1)) for k, v in value.items()]))
    return (type(value), repr(value))


def _is_one_of(value, options, keyword, path):
    try:
        key = _key(value)
    except _TooDeep:
        key = None  # equal to no option, because a deeper option is refused below
    try:
        return any(key == _key(option) for option in options)
    except _TooDeep:
        raise UnsupportedSchema(path, f'the schema has an unsupported {keyword}: it is nested too deeply') from None


def _unique(value, path):
    try:
        return len(set(map(_key, value))) == len(value)
    except _TooDeep:
        _fail(path, 'is nested too deeply', StricterThanSchema)


def _check_node(schema, path):
    """Refuse a schema that ``validate`` could not enforce, whatever the value is. Looks one level deep."""
    if not isinstance(schema, dict):
        raise UnsupportedSchema(path, 'the schema is not an object')
    if not KEYWORDS.issuperset(schema):
        raise UnsupportedSchema(path, f'the schema has unsupported keyword(s) {sorted(set(schema) - KEYWORDS, key=str)}')
    for keyword, setting in schema.items():
        if keyword in WELL_FORMED and not WELL_FORMED[keyword](setting):
            shown = f' {setting!r}' if keyword == 'type' else ''
            raise UnsupportedSchema(path, f'the schema has an unsupported {keyword}{shown}')
        # A child is refused here too, because the value may not reach it.
        if keyword == 'properties':
            for name, child in setting.items():
                if not isinstance(child, dict):
                    raise UnsupportedSchema(f'{path}.{name}'.lstrip('.'), 'the schema is not an object')
        elif keyword == 'items' and not isinstance(setting, dict):
            raise UnsupportedSchema(f'{path}[0]', 'the schema is not an object')
        elif keyword in BRANCHES and not all(isinstance(child, dict) for child in setting):
            raise UnsupportedSchema(path, 'the schema is not an object')


def _kind(schema, value, path):
    """The type whose rules apply to this value. Without a ``type`` it is the value's own type."""
    if 'type' not in schema:
        return next((kind for kind, (matches, _) in TYPES.items() if matches(value)), None)
    listed = isinstance(schema['type'], list)
    kinds = schema['type'] if listed else [schema['type']]
    for kind in kinds:
        if TYPES[kind][0](value):
            return kind
    whole = 'integer' in kinds and isinstance(value, float) and value.is_integer()
    _fail(path, f'must be one of the types {kinds}' if listed else TYPES[kinds[0]][1],
          StricterThanSchema if whole else OpsError)


def _matches(branches, value, path, depth):
    """How many branches accept the value, and the refusal to raise when that number is wrong."""
    count, refusal = 0, OpsError
    for branch in branches:
        try:
            _validate(branch, value, path, depth + 1)
            count += 1
        except UnsupportedSchema:
            raise
        except StricterThanSchema:
            refusal = StricterThanSchema
        except OpsError:
            pass
    return count, refusal


def validate(schema, value, path=''):
    try:
        return _validate(schema, value, path, 0)
    except RecursionError:  # the caller had already used most of the stack
        _fail(path, 'is nested too deeply', StricterThanSchema)


def _validate(schema, value, path, depth):
    if depth > MAX_DEPTH:
        _fail(path, 'is nested too deeply', StricterThanSchema)
    _check_node(schema, path)
    if 'enum' in schema and not _is_one_of(value, schema['enum'], 'enum', path):
        _fail(path, f"must be one of {schema['enum']}")
    if 'const' in schema and not _is_one_of(value, [schema['const']], 'const', path):
        _fail(path, f"must be {schema['const']!r}")
    kind = _kind(schema, value, path)
    if kind == 'object':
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
        if len(value) > schema.get('maxProperties', len(value)):
            _fail(path, f"allows at most {schema['maxProperties']} field(s)")
        for key, item in value.items():
            if key in props:
                _validate(props[key], item, f'{path}.{key}'.lstrip('.'), depth + 1)
    elif kind == 'array':
        low, high = schema.get('minItems', 0), schema.get('maxItems', MAX_ITEMS)
        if len(value) < low and 'maxItems' not in schema:
            _fail(path, f'must have at least {low} items')
        if not low <= len(value) <= high:
            _fail(path, f'must have {low}-{high} items', OpsError if 'maxItems' in schema else StricterThanSchema)
        if schema.get('uniqueItems') and not _unique(value, path):
            _fail(path, 'items must be unique')
        for i, item in enumerate(value):
            _validate(schema.get('items', {}), item, f'{path}[{i}]', depth + 1)
    elif kind == 'string':
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', 10 ** 7):
            _fail(path, f"length must be {schema.get('minLength', 0)}-{schema.get('maxLength')}",
                  StricterThanSchema if 'maxLength' not in schema and len(value) > 10 ** 7 else OpsError)
        if 'pattern' in schema and not re.fullmatch(schema['pattern'], value):
            _fail(path, 'has an invalid format',
                  StricterThanSchema if re.search(schema['pattern'], value) else OpsError)
        if '\x00' in value:
            _fail(path, 'must not contain NUL', StricterThanSchema)
        try:
            value.encode()
        except UnicodeEncodeError:
            _fail(path, 'must not contain a lone surrogate', StricterThanSchema)
    elif kind in ('number', 'integer'):
        if isinstance(value, int):  # never math.isfinite: it overflows on a large integer
            if not -SAFE_INTEGER <= value <= SAFE_INTEGER:
                _fail(path, 'must be a safe integer', StricterThanSchema)
        elif not math.isfinite(value):
            _fail(path, 'must be finite', StricterThanSchema)
        if 'minimum' in schema and value < schema['minimum']:
            _fail(path, f"must be >= {schema['minimum']}", minimum=schema['minimum'])
        if 'maximum' in schema and value > schema['maximum']:
            _fail(path, f"must be <= {schema['maximum']}", maximum=schema['maximum'])
        if 'exclusiveMinimum' in schema and value <= schema['exclusiveMinimum']:
            _fail(path, f"must be > {schema['exclusiveMinimum']}", exclusiveMinimum=schema['exclusiveMinimum'])
        if 'exclusiveMaximum' in schema and value >= schema['exclusiveMaximum']:
            _fail(path, f"must be < {schema['exclusiveMaximum']}", exclusiveMaximum=schema['exclusiveMaximum'])
    for branch in schema.get('allOf', ()):
        _validate(branch, value, path, depth + 1)
    if 'anyOf' in schema:
        count, refusal = _matches(schema['anyOf'], value, path, depth)
        if not count:
            _fail(path, 'must match at least one of the allowed forms', refusal)
    if 'oneOf' in schema:
        count, refusal = _matches(schema['oneOf'], value, path, depth)
        if count != 1 or refusal is StricterThanSchema:
            _fail(path, 'must match exactly one of the allowed forms', refusal)
    return value


def check_schema(schema, path='', depth=0):
    """Raise ValueError, naming the path, for a schema ``validate`` could not fully enforce."""
    def refuse(message):
        raise ValueError(f"{path or 'schema'}: {message}")

    if depth > MAX_DEPTH:
        refuse('is nested too deeply')
    if not isinstance(schema, dict):
        refuse('must be an object')
    unknown = sorted(set(schema) - KEYWORDS, key=str)
    if unknown:
        refuse(f'unsupported keyword(s) {unknown}')
    if not {'type', 'enum', 'const', *BRANCHES} & set(schema):
        refuse('accepts any type')

    kinds = []
    if 'type' in schema:
        kinds = schema['type'] if isinstance(schema['type'], list) else [schema['type']]
        if not _types(schema['type']):
            refuse(f"unknown type {schema['type']!r}")
        if len(set(kinds)) != len(kinds):
            refuse('type lists the same type twice')
    if 'enum' in schema and not (isinstance(schema['enum'], list) and schema['enum']):
        refuse('enum must be a non-empty array')
    for name in ('enum', 'const'):
        try:
            _key(schema.get(name), -1 if name == 'enum' else 0)  # the limit is for each option
        except _TooDeep:
            refuse(f'{name} is nested too deeply')

    if 'pattern' in schema:
        if not isinstance(schema['pattern'], str):
            refuse('pattern must be a string')
        error = _pattern_error(schema['pattern'])
        if error is not None:
            refuse(f'pattern does not compile: {error}')

    for name in BOUNDS:
        if name in schema and not _number(schema[name]):
            refuse(f'{name} must be a finite number')
    for name in (name for pair in COUNTS for name in pair):
        if name in schema and not _count(schema[name]):
            refuse(f'{name} must be a non-negative integer')
    for low, high in (('minimum', 'maximum'), *COUNTS):
        if low in schema and high in schema and schema[low] > schema[high]:
            refuse(f'{low} is above {high}')
    for low, high in (('minimum', 'exclusiveMaximum'), ('exclusiveMinimum', 'maximum'),
                      ('exclusiveMinimum', 'exclusiveMaximum')):
        if low in schema and high in schema and schema[low] >= schema[high]:
            refuse(f'{low} is not below {high}')

    for name in ('additionalProperties', 'uniqueItems'):
        if not isinstance(schema.get(name, True), bool):
            refuse(f'{name} must be true or false')  # a schema here is not enforced
    properties, required = schema.get('properties', {}), schema.get('required', [])
    if not isinstance(properties, dict):
        refuse('properties must be an object')
    if not isinstance(required, list) or not all(isinstance(name, str) for name in required):
        refuse('required must be an array of strings')
    if schema.get('additionalProperties') is False:
        missing = sorted(set(required) - set(properties))
        if missing:
            refuse(f'required name(s) {missing} are not in properties')

    for name, child in properties.items():
        check_schema(child, f'{path}.{name}'.lstrip('.'), depth + 1)
    if 'items' in schema:
        check_schema(schema['items'], f'{path}[]', depth + 1)
    elif 'array' in kinds:
        refuse('items is missing, so an item may have any type')
    for keyword in BRANCHES:
        if keyword in schema:
            if not (isinstance(schema[keyword], list) and schema[keyword]):
                refuse(f'{keyword} must be a non-empty array')
            for i, child in enumerate(schema[keyword]):
                check_schema(child, f'{path}.{keyword}[{i}]'.lstrip('.'), depth + 1)
