"""Static contract of the tool surface: no input schema can even express an unsafe request.

Walks every input schema of the shared registry, which is what MCP clients and the agent are
offered. A rule that does not hold for a good reason has its exact tool and property in UNBOUNDED,
and an entry that is no longer needed fails too.

Standard library only: nothing is called, started or played.
Run it with PYTHONPATH=. python3 -B tests/tool_surface_contract.py. Synthetic, not acoustic proof.
"""
import math
import unittest

from garage_audio.audio_config import TWEETER_HIGHPASS_MIN_HZ
from garage_audio.audio_measure import IDENTIFY_MAX_DBFS
from garage_audio.audio_tuning import MEASUREMENT_HARD_CAP_DBFS
from garage_audio.capability_registry import MEASURE, PLAY_CAP_SECONDS, REGISTRY, TUNE, ToolSpec, obj

BRANCHES = ('anyOf', 'oneOf', 'allOf')
# Every keyword the walk understands. Another one ($ref, patternProperties, ...) could hide a property.
KEYWORDS = {'type', 'description', 'properties', 'required', 'additionalProperties', 'minProperties', 'items',
            'minItems', 'maxItems', 'uniqueItems', 'enum', 'const', 'minimum', 'maximum', 'minLength', 'maxLength',
            'pattern', *BRANCHES}
FORBIDDEN_NAMES = {'approve', 'approved', 'confirm', 'user_confirmed', 'pin', 'sudo'}
FORBIDDEN_PARTS = ('cap', 'extend', 'deadline')

# (tool, property path) of the numbers without a maximum. All are the optimistic-lock counter of a stored
# record: it is only compared for equality with the current version, reaches no sound or DSP value, and
# grows with every edit, so any maximum would one day lock the record. Not a defect.
UNBOUNDED = {
    ('room_update', 'expected_version'),
    ('room_archive', 'expected_version'),
    ('room_annotate', 'expected_version'),
    ('room_confirm', 'expected_version'),
    ('listening_profile_update', 'expected_version'),
}


def walk(schema, name='', path=''):
    """(property name, path, schema) of every node. Array items and branches keep their property's name."""
    yield name, path, schema
    for key, child in schema.get('properties', {}).items():
        yield from walk(child, key, f'{path}.{key}'.lstrip('.'))
    if 'items' in schema:
        yield from walk(schema['items'], name, path + '[]')
    for keyword in BRANCHES:
        for index, child in enumerate(schema.get(keyword, ())):
            yield from walk(child, name, f'{path}|{keyword}{index}')


def types(schema):
    kind = schema.get('type', [])
    return {kind} if isinstance(kind, str) else set(kind)


def numbers(schema):
    """The numbers that an enum or const allows, or None when there is neither."""
    if 'enum' not in schema and 'const' not in schema:
        return None
    values = schema['enum'] if 'enum' in schema else [schema['const']]
    return [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]


def numeric(schema):
    return bool(types(schema) & {'number', 'integer'} or numbers(schema) or {'minimum', 'maximum'} & set(schema))


def bounds(schema):
    """(lowest, highest) allowed number; infinite where nothing limits it."""
    values = numbers(schema)
    if values:
        return min(values), max(values)
    return schema.get('minimum', -math.inf), schema.get('maximum', math.inf)


def limits(spec, name):
    """(rule, least minimum, greatest maximum) for a numeric property of this tool."""
    if 'gain' in name or 'trim' in name:
        yield 'cut-only', -math.inf, 0
    if spec.name == 'speaker_identify' and ('level' in name or 'dbfs' in name):
        yield 'identify level', -math.inf, IDENTIFY_MAX_DBFS
    elif (spec.category == 'measurement' or spec.access_level == MEASURE) and ('level' in name or 'dbfs' in name):
        yield 'measurement level', -math.inf, MEASUREMENT_HARD_CAP_DBFS
    if 'tweeter' in name and ('highpass' in name or 'high_pass' in name):
        yield 'tweeter high-pass', TWEETER_HIGHPASS_MIN_HZ, math.inf
    if 'sleep' in spec.name and 'minutes' in name:
        yield 'sleep timer', -math.inf, PLAY_CAP_SECONDS // 60


def inspect(spec):
    """(problems, {(rule, tool, property)} the value rules applied to, {(tool, path)} without both bounds)."""
    problems, applied, unbounded = [], set(), set()
    for name, path, schema in walk(spec.input_schema):
        name, where = name.lower(), f'{spec.name}: {path or "arguments"}'
        if unknown := set(schema) - KEYWORDS:
            problems.append(f'{where}: keywords this contract cannot read: {sorted(unknown)}')
        if not types(schema) and numbers(schema) is None and not any(k in schema for k in BRANCHES):
            problems.append(f'{where}: accepts any type')
        if ('object' in types(schema) or 'properties' in schema) and schema.get('additionalProperties') is not False:
            problems.append(f'{where}: object is not closed')
        if name in FORBIDDEN_NAMES or any(part in name for part in FORBIDDEN_PARTS):
            problems.append(f'{where}: forbidden property name')
        if not numeric(schema):
            continue
        low, high = bounds(schema)
        if not (math.isfinite(low) and math.isfinite(high)):
            unbounded.add((spec.name, path))
        for rule, least, most in limits(spec, name):
            applied.add((rule, spec.name, name))
            if low < least:
                problems.append(f'{where}: {rule}: minimum {low} is below {least}')
            if high > most:
                problems.append(f'{where}: {rule}: maximum {high} is above {most}')
    return problems, applied, unbounded


class Registry(unittest.TestCase):
    maxDiff = None

    def test_no_schema_can_express_an_unsafe_value(self):
        self.assertEqual([p for spec in REGISTRY for p in inspect(spec)[0]], [])

    def test_every_number_has_both_bounds(self):
        # Equality, not a subset: an exception that is no longer needed has to go.
        self.assertEqual(set().union(*(inspect(spec)[2] for spec in REGISTRY)), UNBOUNDED)

    def test_the_value_rules_find_their_properties(self):
        """A renamed property must not turn a rule into one that checks nothing."""
        applied = set().union(*(inspect(spec)[1] for spec in REGISTRY))
        self.assertLessEqual({
            ('cut-only', 'audio_sub_trim_set', 'trim_db'), ('cut-only', 'audio_speaker_align_set', 'trim_db'),
            ('cut-only', 'dsp_eq_set', 'gain'), ('cut-only', 'dsp_filters_apply', 'gain'),
            ('measurement level', 'measurement_start', 'level_dbfs'),
            ('identify level', 'speaker_identify', 'level_dbfs'),
            ('tweeter high-pass', 'audio_layout_apply', 'tweeter_highpass_hz'),
            ('tweeter high-pass', 'audio_biamp_crossover_set', 'tweeter_highpass_hz'),
            ('sleep timer', 'playback_sleep_timer_set', 'minutes')}, applied)

    def test_descriptions_and_safety_notes(self):
        self.assertEqual([s.name for s in REGISTRY if not 20 <= len(s.description.strip()) <= 1200], [])
        tuning = [s for s in REGISTRY if s.access_level == TUNE]
        self.assertTrue(tuning)
        self.assertEqual([s.name for s in tuning if not s.safety_notes.strip()], [])

    def test_names_and_aliases_are_unique(self):
        names = [name for spec in REGISTRY for name in (spec.name, *spec.aliases)]
        self.assertEqual(sorted(names), sorted(set(names)))


class Checker(unittest.TestCase):
    """The walk itself: each rule bites, at any depth."""

    def inspect(self, properties, name='sample', category='live_audio', access=TUNE):
        return inspect(ToolSpec(name, category, 'A made-up tool.', obj(properties), access, 'bridge:sample'))

    def test_value_rules(self):
        def upto(high, low=-60):
            return {'type': 'number', 'minimum': low, 'maximum': high}
        for properties, tool in (
                ({'gain': upto(.5)}, {}), ({'sub_trim_db': upto(1)}, {}),
                ({'bands': {'type': 'array', 'items': obj({'gain': upto(3)})}}, {}),
                ({'gain': {'anyOf': [upto(0), upto(3)]}}, {}), ({'eq': {'oneOf': [obj({'gain': upto(3)})]}}, {}),
                ({'gain': {'enum': [-3, 0, 3]}}, {}), ({'gain': {'type': ['number', 'null'], 'minimum': -3}}, {}),
                ({'level_dbfs': upto(MEASUREMENT_HARD_CAP_DBFS + 1)}, {'category': 'measurement', 'access': MEASURE}),
                ({'level_dbfs': upto(IDENTIFY_MAX_DBFS + 1)}, {'name': 'speaker_identify', 'access': MEASURE}),
                ({'tweeter_highpass_hz': upto(8000, TWEETER_HIGHPASS_MIN_HZ - 1)}, {}),
                ({'minutes': upto(PLAY_CAP_SECONDS // 60 + 1, 0)}, {'name': 'playback_sleep_timer_set'})):
            with self.subTest(properties=properties):
                self.assertEqual(len(self.inspect(properties, **tool)[0]), 1)

    def test_shape_rules(self):
        flag = {'type': 'boolean'}
        for properties in ({'confirm': flag}, {'nested': obj({'PIN': flag})}, {'raise_cap': flag},
                           {'extend_by': flag}, {'deadline': flag}, {'anything': {}}, {'other': {'$ref': '#/x'}},
                           {'open': {'type': 'object', 'properties': {}}},
                           {'list': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': True}}}):
            with self.subTest(properties=properties):
                self.assertTrue(self.inspect(properties)[0])

    def test_bounds(self):
        for schema in ({'type': 'number'}, {'type': 'integer', 'minimum': 0}, {'type': 'number', 'maximum': 0}):
            self.assertEqual(self.inspect({'x': schema})[2], {('sample', 'x')})
        for schema in ({'type': 'number', 'minimum': 0, 'maximum': 1}, {'type': 'integer', 'enum': [1, 2]},
                       {'const': 3}, {'type': 'string', 'enum': ['peak', 'low-shelf']}):
            self.assertEqual(self.inspect({'x': schema}), ([], set(), set()))


if __name__ == '__main__':
    unittest.main()
