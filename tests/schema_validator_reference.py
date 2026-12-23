"""Our schema validator against jsonschema's Draft 2020-12 (synthetic values, no network, no files).

Whatever ``validate`` accepts must be valid for the reference. The other way round, ``validate`` may
refuse a valid value only through one of its stricter rules (``StricterThanSchema``).
Skipped when jsonschema is not installed; CI installs it from requirements.lock.
"""
import copy
import math
import random
import unittest

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None

from garage_audio import agent_harness
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import MAX_DEPTH, StricterThanSchema, check_schema, validate

SAFE = 2 ** 53
HUGE = 10 ** 400
RANDOM_VALUES = 150  # for each schema

DEEP = []
for _ in range(MAX_DEPTH + 1):
    DEEP = [DEEP]

TEXT, INTEGER, NUMBER, NULL = ({'type': kind} for kind in ('string', 'integer', 'number', 'null'))
SYNTHETIC = {
    'const integer': {'const': 1},
    'const false': {'const': False},
    'const null': {'const': None},
    'const object': {'const': {'a': [1, True], 'b': None}},
    'enum mixed': {'enum': [0, True, 2.0, 'a', None, [1], {'a': False}]},
    'enum integer': {'type': 'integer', 'enum': [0, 1, 5]},
    'null': NULL,
    'types': {'type': ['string', 'null', 'integer'], 'maxLength': 2, 'minimum': 1},
    'types number': {'type': ['integer', 'number'], 'maximum': 4},
    'types containers': {'type': ['array', 'object', 'boolean'], 'items': INTEGER, 'maxItems': 2, 'maxProperties': 1},
    'exclusive integer': {'type': 'integer', 'exclusiveMinimum': 0, 'exclusiveMaximum': 10},
    'exclusive number': {'type': 'number', 'exclusiveMinimum': -0.5, 'exclusiveMaximum': 0.5},
    'mixed bounds': {'type': 'number', 'minimum': -1, 'exclusiveMaximum': 1.5},
    'pattern unanchored': {'type': 'string', 'pattern': 'a[0-9]', 'minLength': 2, 'maxLength': 4},
    'properties count': {'type': 'object', 'minProperties': 1, 'maxProperties': 2},
    'object': {'type': 'object', 'properties': {'a': INTEGER, 'b': {'type': ['string', 'null']}},
               'required': ['a'], 'maxProperties': 2, 'additionalProperties': False},
    'unique': {'type': 'array', 'uniqueItems': True, 'minItems': 1, 'maxItems': 4,
               'items': {'type': ['integer', 'number', 'boolean', 'null', 'string']}},
    'unique nested': {'type': 'array', 'uniqueItems': True, 'items': {'anyOf': [
        {'type': 'array', 'items': {'type': ['integer', 'boolean']}}, {'type': 'object'}]}},
    'anyOf': {'anyOf': [NULL, {'type': 'integer', 'minimum': 1}, {'type': 'string', 'maxLength': 2}]},
    'oneOf ranges': {'oneOf': [{'type': 'integer', 'minimum': 1}, {'type': 'integer', 'maximum': 5}]},
    'oneOf integer or number': {'oneOf': [INTEGER, NUMBER]},
    'oneOf pattern or text': {'oneOf': [{'type': 'string', 'pattern': 'a'}, TEXT]},
    'oneOf objects': {'oneOf': [{'type': 'object'}, {'type': 'object', 'properties': {'a': INTEGER, 'b': TEXT}}]},
    'oneOf nested': {'oneOf': [{'anyOf': [INTEGER, NULL]}, {'oneOf': [NUMBER, TEXT]}, {'allOf': [NULL]}]},
    'allOf': {'allOf': [{'type': 'integer', 'minimum': 1}, {'type': 'number', 'exclusiveMaximum': 5}]},
    'branches and siblings': {'type': 'integer', 'maximum': 5, 'anyOf': [{'const': 2}, {'enum': [4, 6]}],
                              'oneOf': [{'const': 2}, {'type': 'integer', 'minimum': 4}]},
}

# Valid under Draft 2020-12, refused here on purpose: (rule, schema, value).
DELIBERATELY_STRICTER_CASES = (
    ('NUL in a string', TEXT, 'a\x00b'),
    ('number that is not finite', NUMBER, math.nan),
    ('number that is not finite', NUMBER, math.inf),
    ('number that is not finite', NUMBER, -math.inf),
    ('integer outside +-2**53', INTEGER, SAFE + 1),
    ('integer outside +-2**53', INTEGER, -SAFE - 1),
    ('integer outside +-2**53', INTEGER, HUGE),
    ('integer outside +-2**53', NUMBER, -HUGE),
    ('lone surrogate in a string', TEXT, '\ud800'),
    ('a pattern matches the whole string', {'type': 'string', 'pattern': 'a'}, 'xa'),
    ('a pattern matches the whole string', {'type': 'string', 'pattern': '^a$'}, 'a\n'),
    ('1.0 is not an integer', INTEGER, 1.0),
    ('nested too deeply', {}, DEEP),
    ('nested too deeply', {'type': 'array'}, DEEP),
    ('nested too deeply', {'type': 'object', 'properties': {'a': {}}}, {'a': DEEP}),
    # Without knowing which branches JSON Schema matches, oneOf refuses when a stricter rule decided one.
    ('oneOf with a stricter refusal', {'oneOf': [{'type': 'integer', 'minimum': 5}, NUMBER]}, 1.0),
)

# Every type, and the values that Python and JSON compare differently.
COMMON = (None, True, False, 0, 1, -1, 2, 0.0, -0.0, 1.0, 1.5, 1e300, SAFE, -SAFE, SAFE + 1, float(SAFE), HUGE, -HUGE,
          math.nan, math.inf, -math.inf, '', 'a', 'xa', 'a1', 'xa1y', 'a\n', '1', '\x00', 'a\x00', '\ud800', 'é',
          '\U0001f50a', 'x' * 200, [], [None], [1], [True], [1.0], ['a'], [[]], {}, {'a': 1}, {'a': True},
          {'a': 1.0}, {'a': HUGE}, {'a': 1, 'b': 'x'}, {'a': 1, 'b': '\x00'}, {'a': 1, 'b': None, 'c': 2},
          {'unknown': 1})
DUPLICATES = ([1, 1], [1, 1.0], [1, True], [0, False], ['a', 'a'], [None, None], [None, False, 0, ''],
              [[1], [1.0]], [[1], [True]], [{'a': 1, 'b': 2}, {'b': 2.0, 'a': 1}], [{'a': 1}, {'a': True}])
# Strings for the patterns of the in-tree schemas. A schema with another pattern needs one more here.
SAMPLES = ('0' * 32, 'a' * 64, '22:30', 'main', 'main.gain', 'a b', 'P1', '555-0100', 'https://a.example/b',
           '20260101T000000.000000Z-0123abcd', '20260102T000000.000000Z-0123abcd', 'model/name-1')


def in_tree_schemas():
    schemas = {f'registry {spec.name}': spec.input_schema for spec in REGISTRY}
    schemas.update({f'ops {name}': tool.schema for name, tool in tools.BY_NAME.items()})
    schemas.update({f'agent {name}': schema for name, schema in agent_harness.OPERATION_SCHEMAS.items()})
    return schemas


def nodes(schema):
    """The schema and every schema inside it."""
    yield schema
    children = [*schema.get('properties', {}).values(), *([schema['items']] if 'items' in schema else [])]
    for child in children + [branch for name in ('anyOf', 'oneOf', 'allOf') for branch in schema.get(name, ())]:
        yield from nodes(child)


def example(schema):
    """A valid value for a simple schema and a likely one for the others."""
    for name in ('const', 'enum'):
        if name in schema:
            return copy.deepcopy(schema[name] if name == 'const' else schema[name][0])
    for name in ('anyOf', 'oneOf', 'allOf'):
        if name in schema and 'type' not in schema:
            return example(schema[name][-1])
    kind = schema.get('type')
    kind = kind[0] if isinstance(kind, list) else kind
    if kind == 'object':
        return {name: example(child) for name, child in schema.get('properties', {}).items()}
    if kind == 'array':
        items = values(schema.get('items', {}), nested=False)
        unique = []
        for item in (item for item in items if accepted(schema.get('items', {}), item)):
            if len(unique) == max(1, schema.get('minItems', 0)):
                break
            if not schema.get('uniqueItems') or accepted({'uniqueItems': True}, [*unique, item]):
                unique.append(item)
        return unique
    if kind == 'string':
        fitting = (text for text in ('a', 'a1', *SAMPLES) if accepted(schema, text))
        return next(fitting, 'a' * schema.get('minLength', 1))
    if kind in ('integer', 'number'):
        low = schema.get('minimum', schema.get('exclusiveMinimum', schema.get('maximum', 1) - 1) + 1)
        return low if accepted(schema, low) else schema.get('maximum', 0)
    return True if kind == 'boolean' else None


def values(schema, nested=True):
    """Values at and around each limit of the schema, then values of every type."""
    result = [example(schema)] if nested else []
    for name in ('minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum'):
        if name in schema:
            bound = schema[name]
            for number in (bound - 1, bound, bound + 1, math.floor(bound), math.ceil(bound)):
                result += [number, float(number)]
            result += [math.nextafter(bound, -math.inf), math.nextafter(bound, math.inf), str(bound)]
    for name in ('minLength', 'maxLength'):
        if name in schema:
            result += ['a' * max(0, schema[name] + step) for step in (-1, 0, 1)]
    if 'pattern' in schema:
        for text in SAMPLES:
            result += [text, text + '\n', 'x' + text, text + '!', text.upper(), text[:-1]]
    for option in [*schema.get('enum', ()), *([schema['const']] if 'const' in schema else [])]:
        result += [option, [option], str(option)]
        if isinstance(option, (bool, int, float)):
            result += [int(option), float(option), bool(option)]
        elif isinstance(option, str):
            result += [option.upper(), option + ' ', option[:-1]]
    for name in ('anyOf', 'oneOf', 'allOf'):
        for branch in schema.get(name, ()):
            result += values(branch, nested)
    if nested and ('items' in schema or 'uniqueItems' in schema):
        item = example(schema.get('items', {}))
        counts = {0, 1, 2} | {max(0, schema[name] + step) for name in ('minItems', 'maxItems') if name in schema
                              for step in (-1, 0, 1)}
        result += [[item] * count for count in sorted(counts)]
        result += [list(range(1, count + 1)) for count in sorted(counts)]
        base = example(schema)
        for changed in values(schema.get('items', {})):
            result += [[changed], [changed, changed], [*base[1:], changed]]
        result += DUPLICATES
    if nested and ('properties' in schema or 'object' in schema.get('type', ())):
        base = example(schema)
        base = base if isinstance(base, dict) else {}
        required = {name: base[name] for name in schema.get('required', ()) if name in base}
        result += [required, {**base, 'unknown': 1}, {**required, 'unknown': HUGE}]
        result += [{name: item for name, item in base.items() if name != left_out} for left_out in base]
        result += [{f'k{i}': i for i in range(max(0, schema[name] + step))}
                   for name in ('minProperties', 'maxProperties') if name in schema for step in (-1, 0, 1)]
        for name, child in schema.get('properties', {}).items():
            for changed in values(child):
                result += [{**base, name: changed}, {**required, name: changed}]
    return result + list(COMMON)


def random_value(rng, schema, depth=0):
    """Usually shaped like the schema, so that the checks inside an object or an array are reached."""
    branches = [branch for name in ('anyOf', 'oneOf', 'allOf') for branch in schema.get(name, ())]
    if branches and rng.random() < 0.8:
        return random_value(rng, rng.choice(branches), depth)
    if depth < 5 and rng.random() < 0.9:
        if schema.get('properties'):
            required = schema.get('required', ())
            value = {name: random_value(rng, child, depth + 1) for name, child in schema['properties'].items()
                     if rng.random() < (0.98 if name in required else 0.5)}
            if rng.random() < 0.05:
                value['unknown'] = rng.choice(COMMON)
            return value
        if 'items' in schema:
            most = min(schema.get('maxItems', 3), 6) + 1
            return [random_value(rng, schema['items'], depth + 1) for _ in range(rng.randint(0, most))]
    if rng.random() < 0.15:
        return rng.choice(COMMON)
    if schema.get('type') in ('integer', 'number'):
        low, high = schema.get('minimum', -10), schema.get('maximum', 10)
        number = rng.uniform(low - 1, high + 1)
        return round(number) if schema['type'] == 'integer' or rng.random() < 0.3 else number
    if 'enum' in schema and rng.random() < 0.9:
        return rng.choice(schema['enum'])
    return example(schema)


def accepted(schema, value):
    try:
        validate(schema, value)
    except OpsError:
        return False
    return True


def short(value):
    try:
        return ascii(value)[:200]
    except ValueError:  # an integer with too many digits to print
        return f'{type(value).__name__} holding a huge integer'


@unittest.skipIf(Draft202012Validator is None, 'jsonschema is not installed')
class Reference(unittest.TestCase):
    def compare(self, name, schema):
        """Compare one schema on all values; return how many were accepted and refused."""
        Draft202012Validator.check_schema(schema)
        check_schema(schema, name)
        reference = Draft202012Validator(schema)
        rng = random.Random(7)
        counts = [0, 0]
        for value in [*values(schema), *(random_value(rng, schema) for _ in range(RANDOM_VALUES))]:
            valid = reference.is_valid(value)
            try:
                validate(schema, value)
            except StricterThanSchema:
                counts[1] += 1
            except OpsError as error:
                counts[1] += 1
                if valid:
                    self.fail(f'{name}: refused ({error}) but valid for the reference: {short(value)}')
            else:
                counts[0] += 1
                if not valid:
                    self.fail(f'{name}: accepted but not valid for the reference: {short(value)}')
        self.assertTrue(all(counts), f'{name}: the values must include accepted and refused ones: {counts}')
        return counts

    def test_in_tree_schemas(self):
        schemas = in_tree_schemas()
        self.assertGreater(len(schemas), 100)
        for name, schema in schemas.items():
            with self.subTest(name=name):
                self.compare(name, schema)

    def test_mcp_server_arguments(self):
        try:
            from garage_audio import mcp_server
        except ImportError as error:
            self.skipTest(f'garage_audio.mcp_server needs the MCP SDK to import here: {error}')
        self.compare('OPERATION_ARGUMENTS', mcp_server.OPERATION_ARGUMENTS)

    def test_synthetic_schemas(self):
        for name, schema in SYNTHETIC.items():
            with self.subTest(name=name):
                self.compare(name, schema)

    def test_every_in_tree_pattern_has_a_matching_sample(self):
        """Otherwise only refusals would be compared for that pattern."""
        for name, schema in in_tree_schemas().items():
            for node in nodes(schema):
                if 'pattern' in node:
                    with self.subTest(name=name, pattern=node['pattern']):
                        self.assertTrue(accepted(node, example(node)), example(node))

    def test_deliberately_stricter(self):
        for rule, schema, value in DELIBERATELY_STRICTER_CASES:
            with self.subTest(rule=rule, value=short(value)):
                self.assertTrue(Draft202012Validator(schema).is_valid(value))
                with self.assertRaises(StricterThanSchema):
                    validate(schema, value)


if __name__ == '__main__':
    unittest.main()
