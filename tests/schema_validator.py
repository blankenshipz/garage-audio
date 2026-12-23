"""The JSON Schema subset validator behind every tool call (stdlib only, nothing is contacted)."""
import sys
import unittest

from garage_audio import agent_harness
from garage_audio.capability_registry import REGISTRY, CapabilityError
from garage_audio.ops_mcp import tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import MAX_DEPTH, StricterThanSchema, UnsupportedSchema, check_schema, validate

HUGE = 10 ** 400
SAFE = 2 ** 53


def nested(depth, inner=None):
    value = [] if inner is None else inner
    for _ in range(depth):
        value = [value]
    return value


def nested_objects(depth):
    value = {}
    for _ in range(depth):
        value = {'a': value}
    return value


def short(value):
    try:
        return repr(value)[:80]
    except (RecursionError, ValueError):  # nested too deeply, or an integer with too many digits
        return type(value).__name__


class Case(unittest.TestCase):
    def accept(self, schema, *values):
        for value in values:
            with self.subTest(schema=schema, value=short(value)):
                self.assertIs(validate(schema, value), value)

    def refuse(self, schema, value, message, path='', **details):
        """The exact message and details: other code and the web page depend on both."""
        with self.subTest(schema=schema, value=short(value)):
            with self.assertRaises(OpsError) as caught:
                validate(schema, value, path)
            self.assertEqual(caught.exception.code, 'invalid_argument')
            self.assertEqual(caught.exception.message, f"{path or 'arguments'}: {message}")
            self.assertEqual(caught.exception.details, details)


class Numbers(Case):
    def test_huge_integer_is_refused_not_a_crash(self):
        for kind in ('integer', 'number'):
            for value in (HUGE, -HUGE):
                self.refuse({'type': kind}, value, 'must be a safe integer')
                self.refuse({'type': kind, 'minimum': 0, 'maximum': 100}, value, 'must be a safe integer')

    def test_safe_integer_boundary(self):
        for kind in ('integer', 'number'):
            self.accept({'type': kind}, SAFE, -SAFE, 0)
            for value in (SAFE + 1, -SAFE - 1):
                self.refuse({'type': kind}, value, 'must be a safe integer')
        self.accept({'type': 'number'}, 1e300)  # the limit is for integers only

    def test_registry_reports_a_huge_integer_as_invalid(self):
        with self.assertRaises(CapabilityError) as caught:
            REGISTRY.validate('audio_volume_set', {'level': HUGE})
        self.assertEqual(caught.exception.code, 'invalid_arguments')
        with self.assertRaises(CapabilityError) as caught:
            REGISTRY.validate('audio_volume_set', {'level': 200})
        self.assertEqual((caught.exception.code, caught.exception.message), ('out_of_range', 'level: must be <= 100'))

    def test_type(self):
        self.accept({'type': 'number'}, 1, 1.5, -0.0)
        self.accept({'type': 'integer'}, 1, -1)
        for value in (True, False, '1', None, [1]):
            self.refuse({'type': 'number'}, value, 'must be a number')
            self.refuse({'type': 'integer'}, value, 'must be an integer')
        for value in (1.5, 1.0, float('nan')):
            self.refuse({'type': 'integer'}, value, 'must be an integer')

    def test_not_finite(self):
        for value in (float('nan'), float('inf'), float('-inf')):
            self.refuse({'type': 'number', 'minimum': 0, 'maximum': 1}, value, 'must be finite')

    def test_bounds_keep_their_message_and_details(self):
        for kind in ('integer', 'number'):
            schema = {'type': kind, 'minimum': -5, 'maximum': 10}
            self.accept(schema, -5, 10)
            self.refuse(schema, -6, 'must be >= -5', minimum=-5)
            self.refuse(schema, 11, 'must be <= 10', maximum=10)
        self.refuse({'type': 'number', 'maximum': -12.0}, -11.5, 'must be <= -12.0', maximum=-12.0)


class JsonEquality(Case):
    def test_enum_does_not_mix_booleans_and_numbers(self):
        self.refuse({'enum': [1]}, True, 'must be one of [1]')
        self.refuse({'enum': [0]}, False, 'must be one of [0]')
        self.refuse({'enum': [True]}, 1, 'must be one of [True]')
        self.refuse({'enum': [False]}, 0.0, 'must be one of [False]')
        self.refuse({'enum': [[1]]}, [True], 'must be one of [[1]]')
        self.refuse({'enum': [{'a': 0}]}, {'a': False}, "must be one of [{'a': 0}]")
        self.refuse({'enum': [None]}, False, 'must be one of [None]')

    def test_enum_accepts_equal_json(self):
        self.accept({'enum': [1]}, 1, 1.0)
        self.accept({'enum': [2.0]}, 2)
        self.accept({'enum': [True, None]}, True, None)
        self.accept({'enum': [{'a': 1, 'b': [2, {'c': 3}]}]}, {'b': [2.0, {'c': 3}], 'a': 1.0})
        self.refuse({'enum': [[1, 2]]}, [2, 1], 'must be one of [[1, 2]]')

    def test_enum_message(self):
        self.accept({'type': 'string', 'enum': ['a', 'b']}, 'a')
        for value in ('c', 1, None, ['a'], HUGE, nested(100_000)):
            self.refuse({'type': 'string', 'enum': ['a', 'b']}, value, "must be one of ['a', 'b']")

    def test_unique_items(self):
        schema = {'type': 'array', 'uniqueItems': True}
        nan = float('nan')
        self.accept(schema, [], [True, 1], [False, 0], [None, False, 0, '', [], {}], ['1', 1], [[1, 2], [2, 1]],
                    [{'a': 1}, {'a': True}], [[1], [True]])
        for value in ([1, 1.0], [0.0, -0.0], ['x', 'x'], [True, True], [None, None], [[1], [1.0]], [nan, nan],
                      [{'a': 1, 'b': 2}, {'b': 2, 'a': 1}], [{'a': [{'b': 1, 'c': 2}]}, {'a': [{'c': 2.0, 'b': 1}]}]):
            self.refuse(schema, value, 'items must be unique')
        self.accept({'type': 'array', 'uniqueItems': False}, [1, 1])

    def test_unique_items_nested_too_deeply(self):
        self.refuse({'type': 'array', 'uniqueItems': True}, [nested(100_000)], 'is nested too deeply')


class Strings(Case):
    def test_lone_surrogate(self):
        for value in ('\ud800', 'a\udfffb', '\udc00\ud800'):
            self.refuse({'type': 'string'}, value, 'must not contain a lone surrogate')
        self.accept({'type': 'string'}, '', '\ud7ff\ue000', '\U0001f50a')

    def test_existing_checks(self):
        self.accept({'type': 'string', 'minLength': 1, 'maxLength': 2}, 'a', 'ab')
        for value in (1, None, True, ['a'], b'a'):
            self.refuse({'type': 'string'}, value, 'must be a string')
        for value in ('', 'abc'):
            self.refuse({'type': 'string', 'minLength': 1, 'maxLength': 2}, value, 'length must be 1-2')
        self.refuse({'type': 'string', 'minLength': 1}, '', 'length must be 1-None')
        self.accept({'type': 'string', 'pattern': '[a-z]+'}, 'abc')
        for value in ('ABC', 'abc1', 'abc\n', ''):
            self.refuse({'type': 'string', 'pattern': '[a-z]+'}, value, 'has an invalid format')
        self.refuse({'type': 'string'}, 'a\x00', 'must not contain NUL')


class Arrays(Case):
    def test_length(self):
        both = {'type': 'array', 'minItems': 1, 'maxItems': 2}
        self.accept(both, [1], [1, 2])
        for value in ([], [1, 2, 3]):
            self.refuse(both, value, 'must have 1-2 items')
        self.refuse({'type': 'array', 'maxItems': 1}, [1, 2], 'must have 0-1 items')

    def test_length_message_without_a_maximum(self):
        self.accept({'type': 'array', 'minItems': 2}, [1, 2])
        self.refuse({'type': 'array', 'minItems': 2}, [1], 'must have at least 2 items')
        self.refuse({'type': 'array'}, [None] * (10 ** 6 + 1), 'must have 0-1000000 items')

    def test_type_and_items(self):
        for value in ('ab', {}, None, (1,)):
            self.refuse({'type': 'array'}, value, 'must be an array')
        schema = {'type': 'array', 'items': {'type': 'integer', 'maximum': 3}}
        self.accept(schema, [], [1, 2])
        self.accept({'type': 'array'}, [1, 'a', None, [], {}])
        with self.assertRaises(OpsError) as caught:
            validate(schema, [1, 9], 'list')
        self.assertEqual(caught.exception.message, 'list[1]: must be <= 3')
        self.assertEqual(caught.exception.details, {'maximum': 3})


class Objects(Case):
    CLOSED = {'type': 'object', 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'object', 'properties': {
        'c': {'type': 'string'}}, 'required': ['c']}}, 'required': ['a'], 'additionalProperties': False}

    def test_type(self):
        for value in ([], 'a', None, 1):
            self.refuse({'type': 'object'}, value, 'must be an object')

    def test_required_and_nested_paths(self):
        self.accept(self.CLOSED, {'a': 1}, {'a': 1, 'b': {'c': 'x', 'other': 1}})
        for value, message in (({}, 'a: is required'), ({'a': 1, 'b': {}}, 'b.c: is required'),
                               ({'a': 'x'}, 'a: must be an integer'),
                               ({'a': 1, 'b': {'c': 2}}, 'b.c: must be a string')):
            with self.subTest(value=value), self.assertRaises(OpsError) as caught:
                validate(self.CLOSED, value)
            self.assertEqual(caught.exception.message, message)

    def test_additional_properties(self):
        self.refuse(self.CLOSED, {'a': 1, 'z': 1, 'y': 2}, "unknown field(s) ['y', 'z']")
        self.refuse(self.CLOSED, {'a': 1, 'z': 1, 2: 2}, "unknown field(s) [2, 'z']")
        self.accept({'type': 'object'}, {}, {'z': 1})
        self.accept({'type': 'object', 'additionalProperties': True}, {'z': 1})

    def test_min_properties(self):
        self.accept({'type': 'object', 'minProperties': 1}, {'a': 1})
        self.accept({'type': 'object', 'minProperties': 0}, {})
        self.refuse({'type': 'object', 'minProperties': 1}, {}, 'needs at least 1 field(s)')
        self.refuse({'type': 'object', 'minProperties': 2}, {'a': 1}, 'needs at least 2 field(s)', path='x')


class Booleans(Case):
    def test_type(self):
        self.accept({'type': 'boolean'}, True, False)
        for value in (0, 1, 'true', None):
            self.refuse({'type': 'boolean'}, value, 'must be true or false')


class NewKeywords(Case):
    def test_const(self):
        self.accept({'const': 'a'}, 'a')
        self.accept({'const': 1}, 1, 1.0)
        self.accept({'const': None}, None)
        self.accept({'const': {'a': [1], 'b': 2}}, {'b': 2, 'a': [1.0]})
        self.refuse({'const': 'a'}, 'b', "must be 'a'")
        self.refuse({'const': 1}, True, 'must be 1')
        self.refuse({'const': False}, 0, 'must be False')
        self.refuse({'const': None}, False, 'must be None')

    def test_any_of(self):
        schema = {'anyOf': [{'type': 'null'}, {'type': 'integer', 'minimum': 1}, {'type': 'integer', 'maximum': 5}]}
        self.accept(schema, None, 0, 3, 9)
        for value in ('a', True, 1.5):
            self.refuse(schema, value, 'must match at least one of the allowed forms')
        self.refuse(schema, HUGE, 'must be a safe integer')

    def test_one_of(self):
        schema = {'oneOf': [{'type': 'integer', 'minimum': 1}, {'type': 'integer', 'maximum': 5}]}
        self.accept(schema, 0, 9)
        for value in (3, 'a'):
            self.refuse(schema, value, 'must match exactly one of the allowed forms')

    def test_one_of_does_not_count_a_stricter_refusal_as_no_match(self):
        """JSON Schema matches each of these values twice, so oneOf must refuse them here as well."""
        text = {'type': 'string'}
        for strict, loose, value in (
                ({'type': 'integer'}, {'type': 'number'}, 1.0),
                ({'type': ['integer', 'null']}, {'type': 'number'}, 1.0),
                ({'type': 'string', 'pattern': 'a'}, text, 'xa'),
                ({'type': 'object', 'properties': {'a': {'type': 'integer'}}}, {'type': 'object'}, {'a': HUGE}),
                ({'type': 'object', 'properties': {'a': {'type': 'number'}}}, {'type': 'object'}, {'a': float('inf')}),
                ({'type': 'object', 'properties': {'a': text}}, {'type': 'object'}, {'a': '\x00'}),
                ({'type': 'object', 'properties': {'a': text}}, {'type': 'object'}, {'a': '\ud800'})):
            for nested_strict in (strict, *({name: [strict]} for name in ('anyOf', 'oneOf', 'allOf'))):
                for branches in ([nested_strict, loose], [loose, nested_strict]):
                    self.refuse({'oneOf': branches}, value, 'must match exactly one of the allowed forms')
            self.accept({'anyOf': [strict, loose]}, value)
        self.accept({'oneOf': [{'type': 'integer'}, {'type': 'number'}]}, 1.5)
        self.accept({'oneOf': [{'type': 'string', 'pattern': 'a'}, text]}, 'x')

    def test_all_of(self):
        schema = {'allOf': [{'type': 'integer', 'minimum': 1}, {'type': 'integer', 'maximum': 5}]}
        self.accept(schema, 1, 5)
        self.refuse(schema, 0, 'must be >= 1', minimum=1)
        self.refuse(schema, 6, 'must be <= 5', maximum=5)

    def test_branches_add_to_the_other_keywords(self):
        for keyword in ('anyOf', 'oneOf', 'allOf'):
            schema = {'type': 'integer', 'maximum': 5, keyword: [{'type': 'integer'}]}
            self.accept(schema, 5)
            self.refuse(schema, 6, 'must be <= 5', maximum=5)

    def test_max_properties(self):
        self.accept({'type': 'object', 'maxProperties': 1}, {}, {'a': 1})
        self.refuse({'type': 'object', 'maxProperties': 1}, {'a': 1, 'b': 2}, 'allows at most 1 field(s)')
        self.refuse({'type': 'object', 'maxProperties': 0}, {'a': 1}, 'allows at most 0 field(s)')

    def test_exclusive_bounds(self):
        for kind in ('integer', 'number'):
            schema = {'type': kind, 'exclusiveMinimum': 0, 'exclusiveMaximum': 10}
            self.accept(schema, 1, 9)
            self.refuse(schema, 0, 'must be > 0', exclusiveMinimum=0)
            self.refuse(schema, 10, 'must be < 10', exclusiveMaximum=10)
        self.accept({'type': 'number', 'exclusiveMinimum': 0}, 5e-324)

    def test_null(self):
        self.accept({'type': 'null'}, None)
        for value in (False, 0, '', [], {}):
            self.refuse({'type': 'null'}, value, 'must be null')

    def test_list_of_types(self):
        schema = {'type': ['string', 'null', 'integer'], 'maxLength': 2, 'minimum': 1}
        self.accept(schema, 'ab', None, 1)
        self.refuse(schema, 'abc', 'length must be 0-2')
        self.refuse(schema, 0, 'must be >= 1', minimum=1)
        for value in (True, 1.5, [], {}):
            self.refuse(schema, value, "must be one of the types ['string', 'null', 'integer']")
        self.accept({'type': ['integer', 'number']}, 1, 1.5)

    def test_keywords_apply_without_a_type(self):
        self.refuse({'maximum': 5}, 6, 'must be <= 5', maximum=5)
        self.refuse({}, HUGE, 'must be a safe integer')
        self.refuse({'anyOf': [{'required': ['a']}, {'required': ['b']}]}, {'c': 1},
                    'must match at least one of the allowed forms')
        self.accept({}, 1, 'a', None, [], {}, True)

    def test_unsupported_schema_fails_closed(self):
        self.accept({'type': 'string', 'description': 'd', 'title': 't'}, 'a')
        self.refuse({'type': 'string', 'format': 'uri', '$ref': '#'}, 'a',
                    "the schema has unsupported keyword(s) ['$ref', 'format']")
        self.refuse({'type': 'text'}, 'a', "the schema has an unsupported type 'text'")
        for kind in ([], ['string', 'text'], None, [['string']]):
            self.refuse({'type': kind}, 'a', f'the schema has an unsupported type {kind!r}')
        self.refuse({'type': 'object', 'additionalProperties': {'type': 'string'}}, {},
                    'the schema has an unsupported additionalProperties')
        self.refuse(True, 'a', 'the schema is not an object')

    def test_no_branch_hides_an_unsupported_keyword(self):
        broken, fine = {'type': 'string', 'format': 'uri'}, {'type': 'string'}
        for schema in ({'anyOf': [broken, fine]}, {'oneOf': [broken, fine]}, {'oneOf': [fine, broken]},
                       {'allOf': [fine, broken]}, {'anyOf': [{'oneOf': [broken]}, fine]}):
            self.refuse(schema, 'a', "the schema has unsupported keyword(s) ['format']")


class Depth(Case):
    DEEP = (MAX_DEPTH + 1, 2_000, 100_000)

    def refuse_as(self, refusal, schema, value, message, path='arguments'):
        with self.subTest(schema=short(schema), value=short(value)):
            with self.assertRaises(refusal) as caught:
                validate(schema, value)
            self.assertEqual(caught.exception.code, 'invalid_argument')
            self.assertEqual(caught.exception.message, f'{path}: {message}')

    def test_deep_value(self):
        for depth in self.DEEP:
            for value in (nested(depth), nested(depth, {'a': 1})):
                for schema in ({}, {'type': 'array'}, {'type': ['array', 'null']}, {'type': 'array', 'items': {}}):
                    self.refuse_as(StricterThanSchema, schema, value, 'is nested too deeply', '[0]' * (MAX_DEPTH + 1))
                self.refuse_as(StricterThanSchema, {'type': 'object', 'properties': {'a': {}}}, {'a': value},
                               'is nested too deeply', 'a' + '[0]' * MAX_DEPTH)

    def test_deep_objects(self):
        schema = {}
        for _ in range(MAX_DEPTH + 1):
            schema = {'type': 'object', 'properties': {'a': schema}}
        for depth in self.DEEP:
            self.refuse_as(StricterThanSchema, schema, nested_objects(depth), 'is nested too deeply',
                           '.'.join('a' * (MAX_DEPTH + 1)))
            # No rule applies below "a", so nothing there is looked at.
            self.accept({'type': 'object', 'properties': {'a': {}}}, nested_objects(depth))
            self.accept({'type': 'object'}, nested_objects(depth), {'b': nested(depth)})

    def test_limit(self):
        for schema in ({}, {'type': 'array'}, {'const': nested(MAX_DEPTH)}, {'enum': [1, nested(MAX_DEPTH)]}):
            self.accept(schema, nested(MAX_DEPTH))

    def test_deep_value_in_branches(self):
        for depth in self.DEEP:
            value = {'a': nested(depth)}
            strict, loose = {'type': 'object', 'properties': {'a': {}}}, {'type': 'object'}
            self.accept({'anyOf': [strict, loose]}, value)
            self.refuse_as(StricterThanSchema, {'anyOf': [strict, {'type': 'null'}]}, value,
                           'must match at least one of the allowed forms')
            for branches in ([strict, loose], [loose, strict]):  # JSON Schema matches both
                self.refuse_as(StricterThanSchema, {'oneOf': branches}, value,
                               'must match exactly one of the allowed forms')

    def test_deep_schema(self):
        for depth in self.DEEP:
            schemas = {}
            for keyword in ('anyOf', 'oneOf', 'allOf'):
                schema = {'type': 'integer'}
                for _ in range(depth):
                    schema = {keyword: [schema]}
                schemas[keyword] = schema
                with self.assertRaisesRegex(ValueError, 'is nested too deeply$'):
                    check_schema(schema)
            self.refuse_as(StricterThanSchema, schemas['allOf'], 1, 'is nested too deeply')
            self.refuse_as(StricterThanSchema, schemas['anyOf'], 1, 'must match at least one of the allowed forms')
            self.refuse_as(StricterThanSchema, schemas['oneOf'], 1, 'must match exactly one of the allowed forms')

    def test_equality_with_a_deep_value_or_a_deep_schema(self):
        for depth in self.DEEP:
            for make in (nested, nested_objects):
                self.refuse({'const': 1}, make(depth), 'must be 1')
                self.refuse({'enum': [[], {}]}, make(depth), 'must be one of [[], {}]')
                self.refuse_as(StricterThanSchema, {'type': 'array', 'uniqueItems': True}, [make(depth)],
                               'is nested too deeply')
                for value in (1, [], make(depth)):
                    for keyword, schema in (('const', {'const': make(depth)}), ('enum', {'enum': ['a', make(depth)]})):
                        message = f'the schema has an unsupported {keyword}: it is nested too deeply'
                        self.refuse_as(UnsupportedSchema, schema, value, message)
                        if value in (1, []):  # a deep array is refused before the branches are tried
                            self.refuse_as(UnsupportedSchema, {'anyOf': [schema, {}]}, value, message)
                        with self.assertRaisesRegex(ValueError, f'^schema: {keyword} is nested too deeply$'):
                            check_schema(schema)

    def test_caller_that_already_used_the_stack(self):
        frame, used = sys._getframe(), 0
        while frame:
            frame, used = frame.f_back, used + 1
        value, limit, caught = nested(MAX_DEPTH), sys.getrecursionlimit(), []
        schemas = ({}, {'const': nested(MAX_DEPTH)}, {'oneOf': [{'const': nested(MAX_DEPTH)}, {'type': 'array'}]},
                   {'anyOf': [{'type': 'array'}]})
        sys.setrecursionlimit(used + 50)
        try:
            for schema in schemas:
                try:
                    validate(schema, value)
                except Exception as error:
                    caught.append(error)
        finally:
            sys.setrecursionlimit(limit)
        self.assertEqual([type(error) for error in caught], [StricterThanSchema] * len(schemas))
        self.assertEqual({error.message for error in caught}, {'arguments: is nested too deeply'})


class MalformedSchema(Case):
    """``validate`` refuses a schema it cannot enforce, whatever the value is, and no branch hides that."""
    NAN, INF = float('nan'), float('inf')
    MALFORMED = {
        **dict.fromkeys(('minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum'),
                        ('0', None, True, [1], {}, NAN, INF, -INF)),
        **dict.fromkeys(('minLength', 'maxLength', 'minItems', 'maxItems', 'minProperties', 'maxProperties'),
                        ('1', None, True, -1, 1.5, NAN, [1], {})),
        **dict.fromkeys(('anyOf', 'oneOf', 'allOf'), (5, None, True, 'ab', {}, {'type': 'null'}, [])),
        'enum': (5, None, True, 'ab', {'a': 1}),
        'required': (5, None, True, 'ab', {'a': 1}, [[1]], [1], ['a', None]),
        'properties': (5, None, True, 'ab', ['a']),
        'additionalProperties': (5, None, 'no', {}, {'type': 'string'}),
        'uniqueItems': (1, None, 'no', {}),
        'pattern': (5, None, True, ['a'], '(', '[', '*', 'a{' + '9' * 5000 + '}'),
    }
    VALUES = (None, True, 1, 1.5, 'a', '', [], [1, 1], {}, {'a': 1})

    def refuse_schema(self, schema, message, values=VALUES):
        wrapped = (schema, {'anyOf': [schema, {}]}, {'anyOf': [{'oneOf': [schema]}, {}]}, {'oneOf': [schema, {}]},
                   {'oneOf': [{}, schema]}, {'allOf': [{}, schema]})
        for candidate in wrapped:
            for value in values:
                with self.subTest(schema=candidate, value=value):
                    with self.assertRaises(UnsupportedSchema) as caught:
                        validate(candidate, value)
                    self.assertEqual(caught.exception.code, 'invalid_argument')
                    self.assertEqual(caught.exception.message, message)

    def test_keyword_values(self):
        for keyword, settings in self.MALFORMED.items():
            for setting in settings:
                self.refuse_schema({keyword: setting}, f'arguments: the schema has an unsupported {keyword}')

    def test_type(self):
        for kind in (5, None, 'text', [], ['string', 5], [['string']], {}):
            for schema in ({'type': kind}, {'type': kind, 'enum': ['z']}):
                self.refuse_schema(schema, f'arguments: the schema has an unsupported type {kind!r}')

    def test_schema_that_is_not_an_object(self):
        for broken in (5, None, True, 'ab', []):
            for value in self.VALUES:
                self.refuse(broken, value, 'the schema is not an object')
            self.refuse_schema({'items': broken}, '[0]: the schema is not an object')
            self.refuse_schema({'properties': {'a': broken}}, 'a: the schema is not an object')
            for keyword in ('anyOf', 'oneOf', 'allOf'):
                self.refuse_schema({keyword: [{}, broken]}, 'arguments: the schema is not an object')

    def test_malformed_below_the_top(self):
        self.refuse_schema({'type': 'object', 'properties': {'a': {'minimum': self.NAN}}},
                           'a: the schema has an unsupported minimum', [{'a': 1}, {'a': 'x'}])
        self.refuse_schema({'type': 'array', 'items': {'pattern': '('}},
                           '[0]: the schema has an unsupported pattern', [[1], ['x']])


class CheckSchema(unittest.TestCase):
    def check_all(self, schemas):
        self.assertTrue(schemas)
        for name, schema in schemas.items():
            with self.subTest(name=name):
                check_schema(schema, name)

    def test_registry(self):
        self.check_all({spec.name: spec.input_schema for spec in REGISTRY})

    def test_ops_tools(self):
        self.check_all({name: tool.schema for name, tool in tools.BY_NAME.items()})

    def test_agent_operations(self):
        self.check_all(agent_harness.OPERATION_SCHEMAS)

    def test_mcp_server(self):
        try:
            from garage_audio import mcp_server
        except ImportError as error:
            self.skipTest(f'garage_audio.mcp_server needs the MCP SDK to import here: {error}')
        self.check_all({'OPERATION_ARGUMENTS': mcp_server.OPERATION_ARGUMENTS})

    def test_accepts_every_supported_form(self):
        for schema in ({'enum': [None]}, {'const': None}, {'type': 'null'}, {'type': ['string', 'null']},
                       {'type': 'object'}, {'type': 'object', 'required': ['a']},
                       {'type': 'object', 'additionalProperties': True, 'title': 't', 'description': 'd'},
                       {'type': 'number', 'minimum': 1, 'maximum': 1}, {'type': 'integer', 'maximum': HUGE},
                       {'type': 'number', 'exclusiveMinimum': 0, 'exclusiveMaximum': 0.5},
                       {'type': 'array', 'items': {'anyOf': [{'type': 'string'}, {'oneOf': [{'const': 1}]}]}},
                       {'allOf': [{'type': 'string', 'pattern': '^a$', 'minLength': 1, 'maxLength': 1}]}):
            with self.subTest(schema=schema):
                check_schema(schema)

    MALFORMED = (
        (True, 'must be an object'),
        ({'type': 'string', 'format': 'uri'}, "unsupported keyword(s) ['format']"),
        ({}, 'accepts any type'),
        ({'description': 'd', 'minimum': 1}, 'accepts any type'),
        ({'type': 'text'}, "unknown type 'text'"),
        ({'type': None}, 'unknown type None'),
        ({'type': []}, 'unknown type []'),
        ({'type': ['string', 1]}, "unknown type ['string', 1]"),
        ({'type': ['string', 'string']}, 'type lists the same type twice'),
        ({'type': 'string', 'pattern': 1}, 'pattern must be a string'),
        ({'type': 'string', 'pattern': '('}, 'pattern does not compile'),
        ({'enum': []}, 'enum must be a non-empty array'),
        ({'enum': 'ab'}, 'enum must be a non-empty array'),
        ({'type': 'number', 'minimum': 2, 'maximum': 1}, 'minimum is above maximum'),
        ({'type': 'number', 'minimum': 1, 'exclusiveMaximum': 1}, 'minimum is not below exclusiveMaximum'),
        ({'type': 'number', 'exclusiveMinimum': 1, 'maximum': 1}, 'exclusiveMinimum is not below maximum'),
        ({'type': 'number', 'exclusiveMinimum': 1, 'exclusiveMaximum': 1},
         'exclusiveMinimum is not below exclusiveMaximum'),
        ({'type': 'string', 'minLength': 2, 'maxLength': 1}, 'minLength is above maxLength'),
        ({'type': 'array', 'items': {'type': 'null'}, 'minItems': 2, 'maxItems': 1}, 'minItems is above maxItems'),
        ({'type': 'object', 'minProperties': 2, 'maxProperties': 1}, 'minProperties is above maxProperties'),
        *(({'type': 'number', name: bound}, f'{name} must be a finite number')
          for name in ('minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum')
          for bound in (float('nan'), float('inf'), float('-inf'), True, '1', None)),
        *(({'type': 'object', name: count}, f'{name} must be a non-negative integer')
          for name in ('minLength', 'maxLength', 'minItems', 'maxItems', 'minProperties', 'maxProperties')
          for count in (-1, 1.5, True, None)),
        ({'type': 'object', 'additionalProperties': {'type': 'string'}}, 'additionalProperties must be true or false'),
        ({'type': 'array', 'items': {'type': 'null'}, 'uniqueItems': 1}, 'uniqueItems must be true or false'),
        ({'type': 'object', 'properties': []}, 'properties must be an object'),
        ({'type': 'object', 'required': 'a'}, 'required must be an array of strings'),
        ({'type': 'object', 'required': [1]}, 'required must be an array of strings'),
        ({'type': 'object', 'properties': {'a': {'type': 'null'}}, 'required': ['a', 'b'],
          'additionalProperties': False}, "required name(s) ['b'] are not in properties"),
        ({'type': 'array'}, 'items is missing, so an item may have any type'),
        ({'type': ['array', 'null']}, 'items is missing, so an item may have any type'),
        *(({name: branches}, f'{name} must be a non-empty array')
          for name in ('anyOf', 'oneOf', 'allOf') for branches in ([], {'type': 'null'})),
    )

    def test_malformed_schema_is_refused_with_its_path(self):
        places = (('schema', lambda s: s),
                  ('a.b', lambda s: {'type': 'object', 'properties': {'a': {'type': 'object', 'properties': {'b': s}}}}),
                  ('a[]', lambda s: {'type': 'object', 'properties': {'a': {'type': 'array', 'items': s}}}),
                  *((f'{name}[1]', lambda s, name=name: {name: [{'type': 'null'}, s]})
                    for name in ('anyOf', 'oneOf', 'allOf')))
        for schema, message in self.MALFORMED:
            for path, wrap in places:
                with self.subTest(schema=schema, path=path):
                    with self.assertRaises(ValueError) as caught:
                        check_schema(wrap(schema))
                    self.assertTrue(str(caught.exception).startswith(f'{path}: {message}'), caught.exception)

    def test_path_prefix(self):
        with self.assertRaisesRegex(ValueError, r'^tool\.a: accepts any type$'):
            check_schema({'type': 'object', 'properties': {'a': {}}}, 'tool')


if __name__ == '__main__':
    unittest.main()
