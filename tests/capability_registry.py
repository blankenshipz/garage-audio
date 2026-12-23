"""Shared tool registry, Docker control bridge and direct apply.

Standard library only: no devices, DSP binary, root or network beyond a loopback fake of the
Music Assistant server. Direct apply runs against the real device worker's configuration store,
switched to hardware through the same isolated seam as audio_config_hardware_apply.py. The two
Application tests need its packages and are skipped without them. Mocks are not hardware proof.
"""
import copy
import http.server
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from garage_audio import audio_container, audio_public, audio_tuning, calibration_lifecycle, control_bridge, measurement
from garage_audio.audio_config import (BIAMP_CROSSOVER_LIMITS, DEFAULT, EQ_LIMITS, FILTER_TYPES, Configurations,
                                       compile_graph, routed_outputs, validate_spec)
from garage_audio.audio_device import LIMITER
from garage_audio.audio_measure import DIRECT_START
from garage_audio.capability_registry import (BOUNDS, BRIDGE, CATEGORIES, DELEGATE, OPERATION, PLAY_CAP_SECONDS, READ,
                                              REGISTRY, CapabilityError, CapabilityRegistry, ToolSpec, obj)
from garage_audio.control_bridge import ControlBridge
from garage_audio.measurement_jobs import JobFailure

try:
    from garage_audio import application
except ImportError:
    application = None

ME = os.getuid()
TOKEN = 'test-token-0123456789-abcdefgh'
PLAYER = 'garage-player'
SUB = dict(DEFAULT, layout='powered-sub-2.1', sub=5)
CUT = {'freq': 80, 'q': 2, 'gain': -4}
REQUIRED = {
    'playback': '''playback_status playback_play playback_pause playback_stop playback_next playback_previous
        playback_queue_get playback_queue_add playback_queue_clear playback_search playback_browse
        playback_source_switch playback_players_list playback_group_set playback_sleep_timer_set
        playback_sleep_timer_get''',
    'live_audio': '''audio_volume_get audio_volume_set audio_mute_set audio_sub_trim_set audio_crossover_set
        audio_preset_apply audio_ab_compare dsp_status dsp_eq_set dsp_filters_apply dsp_revert audio_speaker_align_set
        audio_layout_apply audio_biamp_crossover_set dsp_snapshot_list dsp_snapshot_save dsp_snapshot_restore dsp_snapshot_delete''',
    'rooms': '''room_list room_get room_create room_update room_archive room_annotate room_confirm
        listening_profile_list listening_profile_get listening_profile_create listening_profile_update
        listening_profile_guide listening_profile_activate''',
    'measurement': '''measurement_status measurement_start speaker_identify measurement_read measurement_import calibration_status
        calibration_start calibration_apply room_correction_propose room_correction_apply''',
    'system': '''system_status system_capabilities hardware_inspect pipewire_status alsa_status health_check logs_read
        recovery_status recovery_run setup_status setup_configure spotify_setup_status ma_enrollment_status
        activity_list''',
    'agent': 'agent_ask',
}


class Registry(unittest.TestCase):
    def test_every_required_tool_is_in_its_category(self):
        for category, names in REQUIRED.items():
            present = {s.name for s in REGISTRY if s.category == category}
            self.assertEqual(set(names.split()) - present, set(), category)
        self.assertEqual({s.category for s in REGISTRY}, set(CATEGORIES))

    def check_schema(self, schema, where):
        if 'anyOf' in schema:
            for index, branch in enumerate(schema['anyOf']):
                self.check_schema(branch, f'{where}|{index}')
        elif schema['type'] == 'object':
            self.assertIs(schema['additionalProperties'], False, where)
            self.assertLessEqual(set(schema['required']), set(schema['properties']), where)
            for key, child in schema['properties'].items():
                self.check_schema(child, f'{where}.{key}')
        elif schema['type'] == 'array':
            self.assertIn('maxItems', schema, where)
            self.check_schema(schema['items'], where + '[]')
        elif schema['type'] == 'string':
            self.assertTrue({'maxLength', 'pattern', 'enum'} & set(schema), where + ' is unbounded')
            re.compile(schema.get('pattern', ''))
        elif schema['type'] in ('number', 'integer'):
            self.assertTrue('enum' in schema or 'minimum' in schema, where + ' is unbounded')
            if 'maximum' in schema:
                self.assertLessEqual(schema['minimum'], schema['maximum'], where)
        else:
            self.assertEqual(schema['type'], 'boolean', where)

    def test_every_tool_is_well_formed_and_has_a_handler(self):
        for spec in REGISTRY:
            with self.subTest(tool=spec.name):
                self.assertRegex(spec.name, r'\A[a-zA-Z0-9_-]{1,64}\Z')
                self.assertGreater(len(spec.description), 15)
                self.check_schema(spec.input_schema, spec.name)
                json.dumps(spec.input_schema, allow_nan=False)
                if spec.handler_key.startswith(BRIDGE):
                    self.assertTrue(callable(getattr(ControlBridge, 'do_' + spec.handler_key[len(BRIDGE):], None)))
        handlers = {BRIDGE + n[3:] for n in vars(ControlBridge) if n.startswith('do_')}
        self.assertEqual(handlers - {s.handler_key for s in REGISTRY}, set(), 'handler without a tool')

    def test_registry_refuses_duplicates_and_open_schemas(self):
        def spec(**changes):
            return ToolSpec(**{'name': 'a', 'category': 'system', 'description': 'd', 'input_schema': obj(),
                               'access_level': READ, 'handler_key': 'bridge:a', **changes})
        registry = CapabilityRegistry([spec(aliases=('b',))])
        for bad in (spec(), spec(name='b'), spec(name='c', aliases=('a',)), spec(name='c', input_schema={'type': 'object'}),
                    spec(name='c', category='x'), spec(name='c', access_level='x'), spec(name='c', handler_key='x')):
            with self.assertRaises(ValueError):
                registry.register(bad)
        self.assertEqual(registry.names(), ['a'])

    def test_aliases_resolve_and_unknown_names_do_not(self):
        self.assertEqual(REGISTRY.get('ma_search').name, 'playback_search')
        for name in ('nope', None, ['x']):
            with self.assertRaises(CapabilityError) as caught:
                REGISTRY.get(name)
            self.assertEqual(caught.exception.code, 'unknown_tool')

    def test_exports_never_drift(self):
        for audience in ('mcp', 'agent'):
            specs = REGISTRY.select(audience)
            expected = [(s.name, s.full_description, s.input_schema) for s in specs]
            self.assertEqual([(t['name'], t['description'], t['inputSchema']) for t in REGISTRY.mcp_tools(audience)], expected)
            self.assertEqual([(t['function']['name'], t['function']['description'], t['function']['parameters'])
                              for t in REGISTRY.openai_tools(audience)], expected)
            self.assertEqual([(t['name'], t['description'], t['parameters'])
                              for t in REGISTRY.openai_tools(audience, style='responses')], expected)
            self.assertEqual([(t['name'], t['description'], t['input_schema'])
                              for t in REGISTRY.anthropic_tools(audience)], expected)
            lines = [x for x in REGISTRY.prompt_summary(audience).splitlines() if x.startswith('- ')]
            self.assertEqual({re.match(r'- (\w+)\(', x)[1] for x in lines}, {s.name for s in specs})
            self.assertEqual(len(lines), len(specs))
            for spec in specs:
                self.assertTrue(any(x.startswith(f'- {spec.name}(') and x.endswith(spec.full_description) for x in lines))
        fields, schemas = REGISTRY.operation_schemas()
        self.assertEqual(list(fields), REGISTRY.names())
        self.assertEqual(schemas['audio_volume_set'], REGISTRY.get('audio_volume_set').input_schema)

    def test_eq_filters_offer_the_three_types_and_no_boost(self):
        tools = {t['function']['name']: t['function']['parameters']['properties'] for t in REGISTRY.openai_tools()}
        items = [tools['dsp_eq_set']['filters']['items'],
                 *(tools['dsp_filters_apply'][c]['items'] for c in ('left', 'right', 'sub'))]
        for item in items:
            properties = item['properties']
            self.assertEqual(properties['type']['enum'], ['Peaking', 'Lowshelf', 'Highshelf'])
            self.assertEqual(properties['type']['enum'], list(FILTER_TYPES))
            self.assertEqual(item['required'], ['freq', 'q', 'gain'])
            self.assertEqual({k: (properties[k]['minimum'], properties[k]['maximum']) for k in item['required']},
                             {'freq': (20, 16000), 'q': (.4, 10), 'gain': (-12, 0)})
        for name in ('dsp_eq_set', 'dsp_filters_apply'):
            self.assertIn('a sub takes only a Lowshelf', REGISTRY.get(name).safety_notes)

    def test_exported_schemas_are_copies(self):
        before = REGISTRY.fingerprint()
        REGISTRY.mcp_tools()[1]['inputSchema']['properties'].clear()
        REGISTRY.anthropic_tools()[1]['input_schema']['properties'].clear()
        self.assertEqual(REGISTRY.fingerprint(), before)

    def test_the_agent_cannot_delegate_to_itself(self):
        self.assertEqual(set(REGISTRY.names()) - {s.name for s in REGISTRY.select('agent')}, {'agent_ask'})
        self.assertEqual(REGISTRY.get('agent_ask').access_level, DELEGATE)

    def test_limits_match_the_enforcing_modules(self):
        self.assertEqual(PLAY_CAP_SECONDS, 4 * 3600)
        self.assertEqual(audio_container.MAX_PLAY, 4 * 3600)
        self.assertEqual(BOUNDS['eq_gain_db'], (-12, 0))
        self.assertEqual(BOUNDS['sub_trim_db'], (-12, 0))
        self.assertEqual((BOUNDS['speaker_trim_db'], BOUNDS['speaker_delay_ms']), ((-24, 0), (0, 20)))
        self.assertEqual(BOUNDS['measurement_dbfs'][1], -12)
        self.assertEqual(BOUNDS['identify_level_dbfs'], (-60, -20))
        self.assertEqual(BOUNDS['sleep_minutes'], (0, 240))
        self.assertEqual(BOUNDS['eq_freq_hz'], EQ_LIMITS['freq'])
        self.assertEqual(BOUNDS['eq_q'], EQ_LIMITS['q'])
        self.assertEqual({k: BOUNDS[k] for k in BIAMP_CROSSOVER_LIMITS}, BIAMP_CROSSOVER_LIMITS)
        for spec in REGISTRY:  # no tool takes a play time, a limiter setting or an MA player
            self.assertFalse({'max_play', 'hours', 'deadline', 'limiter_db', 'player_id'} & set(spec.input_schema['properties']))


class FakeMA(http.server.BaseHTTPRequestHandler):
    """Music Assistant's ``POST /api`` JSON RPC with one real player state."""

    def log_message(self, *args): pass

    def do_POST(self):
        server = self.server
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.headers['Authorization'] != 'Bearer ' + TOKEN:
            return self.answer(401, {'error': 'no'})
        command, args = body['command'], body['args']
        server.calls.append((command, args))
        if command in server.failing:
            return self.answer(200, {'error_code': 5, 'details': 'secret upstream text', 'message_id': 'x'})
        player = server.player
        if command == 'players/cmd/volume_set': player['volume_level'] = args['volume_level']
        if command == 'players/cmd/volume_mute': player['volume_muted'] = args['muted']
        result = {'players/all': [{'player_id': 'other', 'available': True}, player],
                  'player_queues/all': [{'queue_id': PLAYER, 'state': 'playing', 'items': 1}],
                  'player_queues/items': [{'queue_item_id': 'q1', 'name': 'Song'}],
                  'music/search': {'tracks': [{'uri': 'library://track/1', 'name': 'Song', 'item_id': '1'}]},
                  'music/browse': [{'name': 'Radio', 'path': 'radio://', 'token': 'x'}]}.get(command)
        self.answer(200, {'message_id': body['message_id'], 'result': result})

    def answer(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Dashboard:
    """Stands in for Application.execute with a scripted device worker."""

    def __init__(self, **results):
        self.calls, self.failing = [], {}
        self.results = {'audio.status': {'state': 'playing', 'readiness': 'playing', 'deadline_remaining': 1234.5,
                                         'device_open': True, 'outputs': [3, 4]},
                        'audio.stop': {'state': 'off'}, 'audio.pause': {'state': 'paused'},
                        'agent.status': {'inference_enabled': False, 'state': 'agent_not_configured'}, **results}

    def __call__(self, operation, args):
        self.calls.append((operation, copy.deepcopy(args)))
        if operation in self.failing:
            return {'ok': False, 'result': None, 'error': {'requirements': [], 'message': 'm', **self.failing[operation]}}
        value = self.results.get(operation, {})
        return {'ok': True, 'result': value(args) if callable(value) else copy.deepcopy(value), 'error': None}


class BridgeCase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        installer = patch.object(control_bridge.ma_enrollment, 'status', return_value={'state': 'unavailable'})
        installer.start(); self.addCleanup(installer.stop)
        self.dashboard = Dashboard()

    def bridge(self, environ=None, **options):
        return ControlBridge(self.dashboard, environ=environ or {}, audit_path=self.root / 'audit.jsonl', **options)

    def ok(self, bridge, tool, **args):
        reply = bridge.call(tool, args)
        self.assertTrue(reply['ok'], reply)
        self.assertIsNone(reply['error'])
        return reply['result']

    def refused(self, bridge, tool, code, **args):
        reply = bridge.call(tool, args)
        self.assertEqual((reply['ok'], reply['result']), (False, None), reply)
        self.assertEqual(reply['error']['code'], code, reply)
        self.assertIsInstance(reply['error']['requirements'], list)
        return reply['error']


class MusicAssistant(BridgeCase):
    def setUp(self):
        super().setUp()
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FakeMA)
        self.server.calls, self.server.failing = [], set()
        self.server.player = {'player_id': PLAYER, 'display_name': 'Garage', 'available': True, 'volume_level': 20,
                              'volume_muted': False, 'source_list': [{'id': 'sp', 'name': 'Spotify', 'passive': False},
                                                                     {'id': 'hid', 'name': 'Hidden', 'passive': True}]}
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5); self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.environ = {'GARAGE_MA_URL': f'http://127.0.0.1:{self.server.server_port}/', 'GARAGE_MA_TOKEN': TOKEN,
                        'GARAGE_MA_PLAYER_ID': PLAYER}
        self.live = self.bridge(self.environ)

    def sent(self, command):
        return [args for name, args in self.server.calls if name == command]

    def test_transport_reaches_only_the_configured_player(self):
        for tool, command in (('playback_play', 'play'), ('playback_pause', 'pause'), ('playback_next', 'next'),
                              ('playback_previous', 'previous')):
            result = self.ok(self.live, tool)
            self.assertEqual(self.sent('players/cmd/' + command), [{'player_id': PLAYER}])
            self.assertIs(result['audible_playback_claimed'], False)
            self.assertEqual(result['play_cap'], {'limit_seconds': 14400, 'extendable': False, 'remaining_seconds': 1234.5})

    def test_play_media_and_queue(self):
        self.ok(self.live, 'playback_play', uri='library://track/1', option='replace')
        self.ok(self.live, 'playback_queue_add', uri='https://radio.example/stream')
        self.ok(self.live, 'playback_queue_add', uri='library://track/2', position='next')
        self.assertEqual([(a['media'], a['option']) for a in self.sent('player_queues/play_media')],
                         [(['library://track/1'], 'replace'), (['https://radio.example/stream'], 'add'),
                          (['library://track/2'], 'next')])
        self.assertEqual(self.ok(self.live, 'playback_queue_get')['items'][0]['name'], 'Song')
        self.ok(self.live, 'playback_queue_clear')
        self.assertEqual(self.sent('player_queues/clear'), [{'queue_id': PLAYER}])

    def test_unsafe_media_uris_are_refused(self):
        for uri in ('file:///etc/passwd', '/etc/passwd', 'http://user:pw@host/x', 'http://', 'library://a b', 'FILE:/x'):
            self.refused(self.live, 'playback_play', 'invalid_media_uri', uri=uri)
            self.refused(self.live, 'playback_queue_add', 'invalid_media_uri', uri=uri)
        self.assertEqual(self.server.calls, [])

    def test_search_browse_and_status(self):
        found = self.ok(self.live, 'ma_search', query='song')  # alias
        self.assertEqual(found['results']['tracks'][0]['uri'], 'library://track/1')
        self.assertEqual(self.ok(self.live, 'playback_browse')['items'], [{'name': 'Radio', 'path': 'radio://'}])
        status = self.ok(self.live, 'playback_status')
        self.assertEqual(status['music_assistant']['player']['volume_level'], 20)
        self.assertEqual(status['worker']['state'], 'playing')

    def test_source_switch(self):
        self.assertEqual(self.ok(self.live, 'playback_source_switch', source='spotify')['source']['id'], 'sp')
        self.assertEqual(self.sent('players/cmd/select_source'), [{'player_id': PLAYER, 'source': 'sp'}])
        error = self.refused(self.live, 'playback_source_switch', 'source_not_found', source='Hidden')
        self.assertEqual(error['details']['available'], [{'id': 'sp', 'name': 'Spotify'}])

    def test_volume_and_mute_with_readback(self):
        self.assertEqual(self.ok(self.live, 'audio_volume_set', level=35)['readback']['level'], 35)
        self.assertIs(self.ok(self.live, 'audio_mute_set', muted=True)['readback']['muted'], True)
        self.assertEqual(self.ok(self.live, 'audio_volume_get'), {'level': 35, 'muted': True, 'range': [0, 100]})

    def test_volume_out_of_range_is_refused_not_clamped(self):
        for level in (-1, 101, 1000):
            error = self.refused(self.live, 'audio_volume_set', 'out_of_range', level=level)
            self.assertTrue({'minimum', 'maximum'} & set(error['details']))
        for level in (50.5, True, '50', None, float('nan'), float('inf')):
            self.assertFalse(self.live.call('audio_volume_set', {'level': level})['ok'])
        self.assertEqual(self.server.calls, [])

    def test_stop_silences_the_worker_first_and_survives_an_ma_failure(self):
        self.server.failing.add('players/cmd/stop')
        result = self.ok(self.live, 'playback_stop')
        self.assertEqual(self.dashboard.calls[0][0], 'audio.stop')
        self.assertEqual((result['stopped'], result['music_assistant']['error']['code']), (True, 'ma_command_failed'))
        self.dashboard.failing['audio.stop'] = {'code': 'audio_unavailable'}
        self.server.failing.clear()
        error = self.refused(self.live, 'playback_stop', 'audio_unavailable')
        self.assertIs(error['details']['music_assistant_stop_submitted'], True)

    def test_failures_are_structured_and_leak_nothing(self):
        self.server.failing.add('players/cmd/play')
        replies = [self.live.call('playback_play')]
        replies.append(self.bridge({**self.environ, 'GARAGE_MA_TOKEN': 'wrong-token-value-000000'}).call('playback_play'))
        replies.append(self.bridge({**self.environ, 'GARAGE_MA_URL': 'http://127.0.0.1:9'}).call('playback_play'))
        replies.append(self.bridge({**self.environ, 'GARAGE_MA_URL': 'http://u:hidden@h'}).call('playback_play'))
        replies.append(self.bridge({**self.environ, 'GARAGE_MA_PLAYER_ID': 'gone'}).call('audio_volume_get'))
        self.assertEqual([r['error']['code'] for r in replies], [
            'ma_command_failed', 'ma_authentication_failed', 'ma_unreachable', 'ma_url_invalid', 'ma_player_not_found'])
        for text in (TOKEN, 'wrong-token-value', 'hidden', 'secret upstream'):
            self.assertNotIn(text, json.dumps(replies))
            self.assertNotIn(text, (self.root / 'audit.jsonl').read_text())

    def test_token_file_and_its_permissions(self):
        path = self.root / 'ma-token'
        path.write_text(TOKEN + '\n')
        path.chmod(0o600)
        environ = {k: v for k, v in self.environ.items() if k != 'GARAGE_MA_TOKEN'}
        bridge = self.bridge({**environ, 'GARAGE_MA_TOKEN_FILE': str(self.root / 'absent'), 'MA_TOKEN_FILE': str(path)})
        self.ok(bridge, 'playback_play')
        path.chmod(0o644)
        self.refused(bridge, 'playback_play', 'ma_credential_invalid')

    def test_enrollment_status(self):
        status = self.ok(self.live, 'ma_enrollment_status')
        self.assertEqual((status['ready'], status['reachable'], status['missing']), (True, True, []))
        status = self.ok(self.bridge({**self.environ, 'GARAGE_MA_PLAYER_ID': ''}), 'ma_enrollment_status')
        self.assertEqual((status['ready'], status['missing']), (False, ['player']))
        self.assertIn(PLAYER, [p['player_id'] for p in status['players']])


class Unconfigured(BridgeCase):
    MA_TOOLS = {'playback_play': {}, 'playback_next': {}, 'playback_previous': {}, 'playback_queue_get': {},
                'playback_queue_add': {'uri': 'library://track/1'}, 'playback_queue_clear': {},
                'playback_search': {'query': 'x'}, 'playback_browse': {}, 'playback_source_switch': {'source': 'x'},
                'playback_players_list': {}, 'playback_group_set': {'member_player_ids': []},
                'audio_volume_get': {}, 'audio_volume_set': {'level': 10}, 'audio_mute_set': {'muted': True}}

    def test_every_ma_tool_says_what_to_set_up(self):
        bridge = self.bridge({'GARAGE_MA_TOKEN': '', 'GARAGE_MA_PLAYER_ID': ' '})  # empty counts as unset
        for tool, args in self.MA_TOOLS.items():
            error = self.refused(bridge, tool, 'ma_not_configured', **args)
            self.assertIn('token', error['details']['missing'])
            self.assertIn('GARAGE_MA_TOKEN_FILE', ' '.join(error['requirements']))
        self.assertIn('playback_stop', bridge.call('audio_mute_set', {'muted': True})['error']['requirements'][0])

    def test_silence_and_status_still_work(self):
        bridge = self.bridge()
        self.assertIs(self.ok(bridge, 'playback_stop')['stopped'], True)
        self.assertEqual(self.ok(bridge, 'playback_pause')['fallback'], 'device_worker')
        status = self.ok(bridge, 'playback_status')
        self.assertIs(status['music_assistant']['configured'], False)
        self.assertEqual(status['play_cap']['remaining_seconds'], 1234.5)

    def test_health_check_reports_the_gaps(self):
        report = self.ok(self.bridge(), 'health_check')
        self.assertIs(report['healthy'], False)
        self.assertTrue(report['next_steps'])


class System(BridgeCase):
    def status_root(self, state):
        root = self.root / 'recovery'
        root.mkdir(exist_ok=True)
        (root / 'recovery-state.json').write_text(json.dumps({'state': state, 'delay': 60, 'outage_attempts': 7}))
        return {'GARAGE_RECOVERY_STATUS_ROOT': str(root)}

    def test_waiting_for_dhcp_is_reported_and_never_restarted(self):
        bridge = self.bridge(self.status_root('waiting_for_dhcp'))
        status = self.ok(bridge, 'recovery_status')
        self.assertEqual((status['state'], status['waiting_for_dhcp'], status['recovers_by_itself'],
                          status['dhcp_outage_attempts']), ('waiting_for_dhcp', True, True, 7))
        self.assertIn('do not restart', status['restart_guidance'])
        self.refused(bridge, 'recovery_run', 'waiting_for_dhcp')
        self.assertIs(self.ok(self.bridge(self.status_root('ready')), 'recovery_status')['waiting_for_dhcp'], False)

    def test_waiting_for_the_device_recovers_by_itself(self):
        status = self.ok(self.bridge(self.status_root('waiting_for_device')), 'recovery_status')
        self.assertEqual((status['waiting_for_dhcp'], status['recovers_by_itself'], status['device_outage_attempts']),
                         (False, True, 7))

    def test_host_only_tools_say_so(self):
        bridge = self.bridge()
        self.assertEqual(self.ok(bridge, 'recovery_status')['state'], 'unavailable')
        self.refused(bridge, 'recovery_run', 'host_service_required')
        self.refused(bridge, 'logs_read', 'host_service_required')

    def test_recovery_runs_through_the_host_service(self):
        host = SimpleNamespace(config=SimpleNamespace(allow_write=True))
        bridge = self.bridge(host=host)
        with patch.object(control_bridge.health, 'recovery_status', return_value={'state': 'stopped'}), \
                patch.object(control_bridge.recovery, 'recover', return_value={'ok': True}) as recover:
            self.ok(bridge, 'recovery_run', action='start')
            recover.assert_called_once_with(host, {'action': 'start', 'force': False})
            host.config.allow_write = False
            self.refused(bridge, 'recovery_run', 'write_disabled')

    def test_alsa_cards(self):
        cards = self.root / 'cards'
        cards.write_text(' 1 [Interface      ]: USB-Audio - Interface\n      a longer line\n')
        self.assertEqual(self.ok(self.bridge(sound_cards=cards), 'alsa_status')['cards'],
                         [{'index': 1, 'id': 'Interface', 'name': 'USB-Audio - Interface'}])
        self.assertIsNone(self.ok(self.bridge(sound_cards=self.root / 'none'), 'alsa_status')['cards'])

    def test_agent_ask_refuses_cleanly_without_a_provider(self):
        self.refused(self.bridge(), 'agent_ask', 'agent_not_configured', message='hello')
        self.assertEqual([op for op, _ in self.dashboard.calls], ['agent.status'])  # no session was created

    def test_passthrough_forwards_exact_arguments(self):
        for spec in REGISTRY:
            if spec.handler_key.startswith(OPERATION) and not spec.input_schema['required']:
                self.ok(self.bridge(), spec.name)
                self.assertEqual(self.dashboard.calls[-1], (spec.handler_key[len(OPERATION):], {}))
        self.ok(self.bridge(), 'room_update', id='a' * 32, expected_version=2, name='Garage')
        self.assertEqual(self.dashboard.calls[-1], ('rooms.update', {'id': 'a' * 32, 'expected_version': 2, 'name': 'Garage'}))

    def test_unexpected_errors_are_contained(self):
        def broken(*_): raise RuntimeError('/secret/path')
        reply = ControlBridge(broken, environ={}).call('system_status')
        self.assertEqual(reply['error']['code'], 'service_unavailable')
        self.assertNotIn('secret', json.dumps(reply))

    def test_audit_has_actions_but_no_text(self):
        bridge = self.bridge()
        self.ok(bridge, 'playback_status')
        bridge.call('audio_volume_set', {'level': 30})
        bridge.call('playback_play', {'uri': 'library://private/name'})
        lines = [json.loads(x) for x in (self.root / 'audit.jsonl').read_text().splitlines()]
        self.assertEqual([(x['tool'], x['ok']) for x in lines], [('audio_volume_set', False), ('playback_play', False)])
        self.assertEqual(lines[0]['arguments'], {'level': 30})
        self.assertNotIn('private', json.dumps(lines))
        self.assertEqual((self.root / 'audit.jsonl').stat().st_mode & 0o777, 0o600)

    def test_an_unwritable_audit_never_blocks_the_action(self):
        bridge = ControlBridge(self.dashboard, environ={}, audit_path=self.root / 'no' / 'dir')
        self.ok(bridge, 'playback_stop')

    def test_listening_profile_without_a_correction_returns_the_next_step(self):
        self.dashboard.results.update({'listening_profiles.get': {'proposal_references': []},
                                       'listening_profiles.guide': {'action': 'import-and-bind-rew-response'}})
        error = self.refused(self.bridge(), 'listening_profile_activate', 'profile_not_ready', id='a' * 32)
        self.assertEqual(error['details']['next_step']['action'], 'import-and-bind-rew-response')

    def test_correction_apply_needs_no_approval_step(self):
        self.dashboard.results['calibration.get'] = {'proposal_available': False, 'analysis_available': False}
        self.ok(self.bridge(), 'calibration_apply', id='a' * 32)
        self.assertEqual([op for op, _ in self.dashboard.calls], [
            'calibration.get', 'calibration.analyze', 'calibration.propose', 'calibration.correction.apply_direct'])


class WorkerCase(BridgeCase):
    """A real worker configuration store in (simulated) hardware mode, and the bridge on it."""

    def setUp(self):
        super().setUp()
        self.worker = w = audio_container.Worker(self.root, self.root / 'evidence')
        self.addCleanup(lambda: (w.closed.set(), w.halt('test_exit')))
        w.closed.set(); w.guardian.join(5)
        w.mode = 'hardware'  # isolated seam; no device admission
        w.outputs = [3, 4, 5]
        w.tuning_policy, w.approvals = self.root / 'tuning.json', self.root / 'approvals'
        w.tuning_owner_uid = ME
        w.approvals.mkdir(mode=0o755)  # stays empty: there is no approval record in this class
        w.configurations = Configurations(w)
        checked = patch('garage_audio.audio_config.subprocess.run',
                        return_value=SimpleNamespace(returncode=0, stdout=b'', stderr=b''))
        checked.start(); self.addCleanup(checked.stop)
        self.profiles = {}
        self.tools = ControlBridge(self.execute, environ={})

    def execute(self, operation, args):
        if operation == 'profiles.get':
            return {'ok': True, 'result': {'profile': self.profiles[args['id']]}, 'error': None}
        try:
            return {'ok': True, 'result': self.worker.configurations.execute(operation, args), 'error': None}
        except (ValueError, PermissionError) as error:
            return {'ok': False, 'result': None, 'error': {
                'code': 'audio_operation_rejected', 'message': 'rejected', 'requirements': [],
                'reason': audio_public.rejection_reason(str(error))}}

    def policy(self, text=None, **changes):
        self.worker.tuning_policy.write_text(text or json.dumps({**audio_tuning.default_tuning(), **changes}))
        self.worker.tuning_policy.chmod(0o644)

    def spec(self):
        return self.worker.configurations.state['configuration']

    def accept(self, spec, mode='file'):
        """Make a role-based configuration the active one ("hardware" needs matching worker outputs)."""
        self.worker.mode = mode
        self.worker.configurations = store = Configurations(self.worker)
        args = {'proposal_id': store.execute('audio.config.propose', {'configuration': spec})['proposal_id']}
        store.execute('audio.config.validate', args)
        store.execute('audio.config.apply_direct', args)

    BIAMP = {'layout': 'bi-amp', 'headroom_db': -9, 'crossover': {'tweeter_highpass_hz': 2500},
             'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}
    DUAL = {'layout': '2.2', 'headroom_db': -6, 'outputs': {'left': 3, 'right': 4, 'sub_1': 5, 'sub_2': 6},
            'alignment': {'sub_2': {'trim_db': -2, 'delay_ms': 1, 'invert': True}}}


class DirectApply(WorkerCase):
    """The bridge's own tools against the store."""

    def test_eq_applies_without_any_approval_or_trial(self):
        result = self.ok(self.tools, 'dsp_eq_set', channel='mains', filters=[CUT])
        self.assertEqual((result['changed'], result['revision']), (True, 1))
        state = self.worker.configurations.state
        self.assertEqual(state['configuration']['correction'], {'left': [CUT], 'right': [CUT], 'sub': []})
        self.assertIsNone(state['trial'])
        self.assertIsNone(self.worker.configurations.trial_deadline)
        self.assertEqual(list(self.worker.approvals.iterdir()), [])
        audit = [json.loads(x) for x in self.worker.configurations.audit_path.read_text().splitlines()]
        self.assertEqual([x['op'] for x in audit], ['apply_direct'])
        self.assertIs(self.ok(self.tools, 'dsp_eq_set', channel='mains', filters=[CUT])['changed'], False)

    def test_the_approval_gated_operation_still_needs_its_record(self):
        self.policy(hardware_apply=True)
        store = self.worker.configurations
        args = {'proposal_id': store.execute('audio.config.propose', {'configuration': dict(SUB, crossover_hz=100)})['proposal_id']}
        store.execute('audio.config.validate', args)
        with self.assertRaisesRegex(PermissionError, 'human approval required'):
            store.execute('audio.config.apply', args)

    def test_filters_apply_keeps_the_other_channels(self):
        self.ok(self.tools, 'dsp_filters_apply', left=[CUT], sub=[dict(CUT, freq=50)])
        self.ok(self.tools, 'dsp_filters_apply', right=[CUT])
        self.assertEqual({k: len(v) for k, v in self.spec()['correction'].items()}, {'left': 1, 'right': 1, 'sub': 1})

    def test_trim_and_crossover(self):
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-3)
        self.ok(self.tools, 'audio_crossover_set', frequency_hz=90)
        self.assertEqual((self.spec()['sub_alignment']['trim_db'], self.spec()['crossover_hz']), (-3, 90))
        self.ok(self.tools, 'audio_crossover_set', sub_lowpass_hz=70)
        self.assertEqual(self.spec()['crossover'], {'mains_highpass_hz': 90, 'sub_lowpass_hz': 70})
        self.ok(self.tools, 'audio_crossover_set', frequency_hz=80)
        self.assertNotIn('crossover', self.spec())

    def test_out_of_range_changes_never_reach_the_worker(self):
        eq = lambda **c: {'channel': 'left', 'filters': [dict(CUT, **c)]}
        for tool, args in (('audio_sub_trim_set', {'trim_db': 1}), ('audio_sub_trim_set', {'trim_db': -12.1}),
                           ('audio_crossover_set', {'frequency_hz': 39}), ('audio_crossover_set', {'frequency_hz': 161}),
                           ('audio_crossover_set', {'mains_highpass_hz': 20}), ('audio_crossover_set', {'sub_lowpass_hz': 201}),
                           ('dsp_eq_set', eq(gain=.1)), ('dsp_eq_set', eq(gain=-13)), ('dsp_eq_set', eq(q=.1)),
                           ('dsp_eq_set', eq(freq=16001)), ('dsp_eq_set', {'channel': 'sub', 'filters': [dict(CUT, freq=301)]}),
                           ('dsp_filters_apply', {'left': [dict(CUT, gain=6)]})):
            with self.subTest(tool=tool, args=args):
                self.refused(self.tools, tool, 'out_of_range', **args)
        for tool, args in (('dsp_eq_set', {'channel': 'left', 'filters': [CUT] * 7}), ('audio_crossover_set', {}),
                           ('audio_crossover_set', {'frequency_hz': 80, 'sub_lowpass_hz': 80}),
                           ('audio_sub_trim_set', {'trim_db': '-3'}), ('audio_sub_trim_set', {'trim_db': -3, 'force': True})):
            self.refused(self.tools, tool, 'invalid_arguments', **args)
        self.assertEqual(self.worker.configurations.state['revision'], 0)

    def test_the_worker_itself_refuses_a_boost(self):
        for bad in (dict(SUB, correction={'left': [dict(CUT, gain=1)], 'right': [], 'sub': []}), dict(SUB, headroom_db=0)):
            with self.assertRaises(ValueError):
                self.worker.configurations.execute('audio.config.propose', {'configuration': bad})

    def test_sub_settings_need_a_routed_sub(self):
        self.worker.outputs = [3, 4]
        self.worker.configurations = Configurations(self.worker)
        self.refused(self.tools, 'audio_sub_trim_set', 'no_sub_routed', trim_db=-3)
        self.refused(self.tools, 'audio_crossover_set', 'no_sub_routed', frequency_hz=80)
        self.refused(self.tools, 'dsp_eq_set', 'no_sub_routed', channel='sub', filters=[CUT])

    def test_owner_off_switch_and_broken_policy_still_refuse(self):
        self.policy()  # present, hardware_apply false
        error = self.refused(self.tools, 'audio_sub_trim_set', 'audio_operation_rejected', trim_db=-3)
        self.assertEqual(error['details']['reason'], 'hardware_apply_disabled')
        self.assertIs(self.ok(self.tools, 'dsp_status')['direct_changes']['available'], False)
        self.policy(text='{')
        error = self.refused(self.tools, 'audio_sub_trim_set', 'audio_operation_rejected', trim_db=-3)
        self.assertEqual(error['details']['reason'], 'tuning_policy_invalid')
        self.assertEqual(self.worker.configurations.state['revision'], 0)
        self.policy(hardware_apply=True)
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-3)

    def test_revert_and_ab(self):
        self.refused(self.tools, 'dsp_revert', 'nothing_to_revert')
        self.refused(self.tools, 'audio_ab_compare', 'nothing_to_compare', action='swap')
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-3)
        self.assertEqual(list(self.ok(self.tools, 'audio_ab_compare', action='status')['diff']), ['sub_alignment'])
        self.ok(self.tools, 'audio_ab_compare', action='swap')
        self.assertNotIn('sub_alignment', self.spec())
        self.ok(self.tools, 'audio_ab_compare', action='swap')
        self.assertEqual(self.spec()['sub_alignment']['trim_db'], -3)
        self.ok(self.tools, 'dsp_revert')
        self.assertEqual(self.spec(), SUB)

    def test_presets(self):
        from garage_audio.profile import DEFAULT as PROFILE
        good, bad = copy.deepcopy(PROFILE), copy.deepcopy(PROFILE)
        good.update(crossover_hz=100, sub_trim=-2)
        good['channels']['left']['peq'] = [CUT]
        for channel in ('left', 'right'):
            good['channels'][channel]['gain'] = -1
        good['channels']['sub']['gain'] = -4
        bad['channels']['left']['mute'] = True
        bad['channels']['sub']['peq'] = [dict(CUT, freq=900)]
        self.profiles.update({'a' * 32: good, 'b' * 32: bad})
        self.ok(self.tools, 'audio_preset_apply', preset='a' * 32)
        # The active headroom stays; the levels become one trim per speaker.
        self.assertEqual((self.spec()['crossover_hz'], self.spec()['headroom_db'], self.spec()['sub_alignment']['trim_db'],
                          [self.spec()['mains_alignment'][side]['trim_db'] for side in ('left', 'right')]),
                         (100, SUB['headroom_db'], -6, [-1, -1]))
        error = self.refused(self.tools, 'audio_preset_apply', 'preset_not_supported', preset='b' * 32)
        self.assertEqual(len(error['details']['problems']), 2)
        self.ok(self.tools, 'audio_preset_apply', preset='flat')
        self.assertNotIn('correction', self.spec())
        self.assertEqual(self.spec()['crossover_hz'], 100)
        self.refused(self.tools, 'audio_preset_apply', 'unknown_preset', preset='loud')

    def test_preset_with_different_mains_and_a_stereo_system(self):
        from garage_audio.profile import DEFAULT as PROFILE
        uneven, sub_level = copy.deepcopy(PROFILE), copy.deepcopy(PROFILE)
        uneven['channels']['left'].update(gain=-2, delay_ms=0.5)
        sub_level['channels']['sub']['gain'] = -3
        self.profiles.update({'a' * 32: uneven, 'b' * 32: sub_level})
        self.ok(self.tools, 'audio_preset_apply', preset='a' * 32)
        self.assertEqual(self.spec()['mains_alignment'], {'left': {'trim_db': -2, 'delay_ms': .5},
                                                          'right': {'trim_db': 0, 'delay_ms': 0}})
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-4)  # a later change keeps the per-speaker values
        self.assertEqual(self.spec()['mains_alignment']['left']['trim_db'], -2)
        self.worker.outputs = [3, 4]
        self.worker.configurations.path.unlink()
        self.worker.configurations = Configurations(self.worker)
        result = self.ok(self.tools, 'audio_preset_apply', preset='a' * 32)  # its sub channel is untouched
        self.assertIsNone(self.spec()['sub'])
        self.assertIn('crossover_hz is not applied', ' '.join(result['notes']))
        self.refused(self.tools, 'audio_preset_apply', 'preset_not_supported', preset='b' * 32)

    def test_a_reset_configuration_is_explained(self):
        self.assertIsNone(self.ok(self.tools, 'dsp_status')['reset_reason'])
        self.worker.configurations.path.write_text('{')
        self.worker.configurations = Configurations(self.worker)
        self.assertEqual(self.ok(self.tools, 'dsp_status')['reset_reason'], 'configuration_reset_invalid')

    # -- role-based layouts --
    def test_role_based_2_1_on_hardware(self):
        self.accept({'layout': '2.1', 'headroom_db': -6, 'outputs': {'left': 3, 'right': 4, 'sub': 5}}, 'hardware')
        self.ok(self.tools, 'dsp_eq_set', channel='mains', filters=[CUT])
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-3)
        self.ok(self.tools, 'audio_crossover_set', sub_lowpass_hz=70)
        spec = self.spec()
        self.assertEqual((spec['correction'], spec['alignment']['sub_1']['trim_db'], spec['crossover']),
                         ({'main_left': [CUT], 'main_right': [CUT]}, -3, {'mains_highpass_hz': 80, 'sub_lowpass_hz': 70}))
        self.assertEqual(spec['outputs'], {'main_left': 3, 'main_right': 4, 'sub_1': 5})

    def test_two_subs_move_together(self):
        self.accept(self.DUAL)
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-3)
        self.assertEqual(self.spec()['alignment'], {'sub_1': {'trim_db': -3, 'delay_ms': 0, 'invert': False},
                                                    'sub_2': {'trim_db': -5, 'delay_ms': 1, 'invert': True}})

    def test_no_tool_moves_a_tweeter_highpass_or_an_output(self):
        from garage_audio.profile import DEFAULT as PROFILE
        self.accept(self.BIAMP)
        self.profiles['a' * 32] = {**copy.deepcopy(PROFILE), 'crossover_hz': 100}
        before = copy.deepcopy(self.spec())
        for args in ({'frequency_hz': 80}, {'mains_highpass_hz': 80}):
            self.refused(self.tools, 'audio_crossover_set', 'no_sub_routed', **args)
        self.refused(self.tools, 'audio_sub_trim_set', 'no_sub_routed', trim_db=-3)
        self.ok(self.tools, 'dsp_eq_set', channel='left', filters=[CUT])
        self.assertEqual(set(self.spec()['correction']), {'high_left', 'low_left'})
        self.ok(self.tools, 'audio_preset_apply', preset='a' * 32)
        self.ok(self.tools, 'audio_preset_apply', preset='flat')
        self.assertEqual([self.spec()[k] for k in ('layout', 'outputs', 'crossover')],
                         [before[k] for k in ('layout', 'outputs', 'crossover')])

    def test_the_worker_guards_the_tweeter_on_the_direct_path(self):
        self.accept(self.BIAMP)
        store = self.worker.configurations
        propose = lambda **crossover: store.execute('audio.config.propose', {'configuration': dict(self.BIAMP, crossover=crossover)})
        for crossover in ({}, {'woofer_lowpass_hz': 2500}, {'tweeter_highpass_hz': 799}):
            with self.assertRaises(ValueError):
                propose(**crossover)
        # Hardware: four outputs never match an installed policy, so the direct path stops as well.
        self.worker.mode = 'hardware'
        args = {'proposal_id': propose(tweeter_highpass_hz=3000)['proposal_id']}
        with self.assertRaisesRegex(PermissionError, 'device policy'):
            store.execute('audio.config.validate', args)
        with self.assertRaises(ValueError):  # not validated
            store.execute('audio.config.apply_direct', args)

    def test_a_raised_tweeter_floor_blocks_edits_below_it(self):
        state = {'revision': 1, 'configuration': self.BIAMP, 'protection': {
            **audio_tuning.default_tuning()['protection'], 'tweeter_highpass_hz': 3000}}
        tools = ControlBridge(Dashboard(**{'audio.config.get': state}), environ={})
        self.refused(tools, 'dsp_eq_set', 'outside_safe_limits', channel='left', filters=[CUT])

    def test_outputs_above_twelve(self):
        spec = {**DEFAULT, 'left': 13, 'right': 14}
        dashboard = Dashboard(**{'audio.config.get': {'revision': 1, 'configuration': spec},
                                 'audio.config.propose': {'proposal_id': 'a' * 64, 'diff': {}},
                                 'audio.config.apply_direct': {'revision': 2}})
        self.ok(ControlBridge(dashboard, environ={}), 'dsp_eq_set', channel='mains', filters=[CUT])

    def test_measured_corrections_and_role_layouts(self):
        """The worker refuses the raw left/right/sub form where it does not fit; the lifecycle maps it to roles."""
        raw = {'left': [CUT], 'right': [CUT], 'sub': []}
        proposal = {'channels': {channel: {'peq': filters} for channel, filters in raw.items()}}
        propose = lambda spec: self.worker.configurations.execute('audio.config.propose', {'configuration': spec})
        stereo = {'layout': '2.0', 'headroom_db': -6, 'outputs': {'left': 3, 'right': 4}}
        sub = {'layout': '2.1', 'headroom_db': -6, 'outputs': {'left': 3, 'right': 4, 'sub': 5}}
        mains = {'main_left': [CUT], 'main_right': [CUT]}
        for spec, expected in ((stereo, mains), (sub, mains), (self.DUAL, mains),
                               (self.BIAMP, {role: [CUT] for role in self.BIAMP['outputs']})):
            with self.subTest(spec['layout']):
                if spec is not sub:
                    with self.assertRaises(ValueError):
                        propose({**spec, 'correction': raw})
                spec = validate_spec(spec)
                candidate = calibration_lifecycle.corrected({'configuration': spec}, proposal)
                self.assertEqual(candidate, {**spec, 'correction': expected})
                self.assertEqual(propose(candidate)['configuration'], candidate)
        for spec in (dict(DEFAULT), SUB):  # the older form keeps its exact three-key correction
            self.assertEqual(calibration_lifecycle.corrected({'configuration': spec}, proposal), {**spec, 'correction': raw})

    def test_an_unknown_layout_is_left_alone(self):
        tools = ControlBridge(Dashboard(**{'audio.config.get': {'revision': 1, 'configuration': {'outputs': []}}}), environ={})
        self.refused(tools, 'audio_sub_trim_set', 'layout_not_supported', trim_db=-3)

    def test_play_cap_is_untouched_by_direct_changes(self):
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-3)
        self.assertEqual(audio_container.MAX_PLAY, 14400)
        self.assertEqual(self.ok(self.tools, 'system_capabilities')['play_cap_seconds'], 14400)

    # -- measurements --
    def test_direct_measurement_admission(self):
        admit = self.worker.measurements._admit
        cap, approvals, record, _ = admit(True)  # no policy file, no record
        self.assertEqual((cap, approvals, record), (audio_tuning.default_tuning()['measurement_max_dbfs'], None, None))
        with self.assertRaisesRegex(PermissionError, 'disabled'):
            admit()
        self.policy()
        with self.assertRaisesRegex(PermissionError, 'disabled'):
            admit(True)
        self.policy(measurement=True, measurement_max_dbfs=-40)
        self.assertEqual(admit(True)[0], -40)
        with self.assertRaisesRegex(PermissionError, 'human approval required'):
            admit()

    def test_measurement_ceiling(self):
        dashboard = Dashboard()
        tools = ControlBridge(dashboard, environ={})
        for level in (-11.9, 0, 6):
            self.refused(tools, 'measurement_start', 'out_of_range', channel='left', level_dbfs=level)
        self.refused(tools, 'measurement_start', 'invalid_arguments', channel='sub', end_hz=500)
        self.assertEqual(dashboard.calls, [])
        self.ok(tools, 'measurement_start', channel='all')
        operation, args = dashboard.calls[-1]
        self.assertEqual(operation, DIRECT_START)
        self.assertEqual((args['program'][0]['level_dbfs'], args['program'][0]['f2'], args['bypass_correction']), (-30, 300, True))


class SessionStore:
    """The parts of Application that calibration_lifecycle uses, in memory."""

    def __init__(self, session):
        self.sessions = {session['id']: copy.deepcopy(session)}

    def read(self, collection, identifier):
        assert collection == 'sessions'
        return copy.deepcopy(self.sessions[identifier])

    def save(self, collection, record):
        assert collection == 'sessions'
        self.sessions[record['id']] = copy.deepcopy(record)

    def session_view(self, record):
        return record


class MeasuredCorrection(WorkerCase):
    """calibration.correction.* on every topology, against the real configuration store in hardware mode."""
    SID = 'a' * 32
    LEFT, RIGHT, BASS = [CUT], [dict(CUT, freq=120)], [dict(CUT, freq=45)]
    TWO = {'schema': 2, 'layout': '2.0', 'headroom_db': -6, 'outputs': {'main_left': 3, 'main_right': 4}}
    ONE_SUB = {'schema': 2, 'layout': '2.1', 'headroom_db': -6, 'crossover': {'mains_highpass_hz': 90, 'sub_lowpass_hz': 70},
               'outputs': {'main_left': 3, 'main_right': 4, 'sub_1': 5}}

    def setUp(self):
        super().setUp()
        request = patch.object(audio_public, 'request', side_effect=lambda operation, args=None:
                               self.worker.configurations.execute(operation, args or {}))
        request.start(); self.addCleanup(request.stop)

    def on(self, spec, **filters):
        """Accept ``spec`` under a device policy that matches it, and store a session with a proposal."""
        spec = validate_spec(spec)
        self.worker.outputs = routed_outputs(spec)
        self.worker.device_policy = {'outputs': self.worker.outputs, 'capabilities': {'channels': 12},
                                     **({'layout': spec['layout']} if len(self.worker.outputs) == 4 else {})}
        if self.worker.configurations.path.exists():
            self.worker.configurations.path.unlink()
        self.accept(spec, 'hardware')
        self.assertEqual(self.spec(), spec)
        self.app = SessionStore({'id': self.SID, 'state': 'proposed', 'plan': {'channels': list(filters)}, 'files': [],
                                 'analysis': {}, 'proposal': {'analysis_revision': measurement.ANALYSIS_REVISION,
                                                              'source': 'measured', 'channels': {
                                                                  c: {'peq': f} for c, f in filters.items()}}})
        return spec

    def run_op(self, name):
        return calibration_lifecycle.execute('calibration.correction.' + name, {'id': self.SID}, self.app)

    def fails(self, name, code):
        before = copy.deepcopy(self.worker.configurations.state)
        with self.assertRaises(JobFailure) as caught:
            self.run_op(name)
        self.assertEqual(caught.exception.code, code, caught.exception)
        self.assertEqual(self.worker.configurations.state, before)
        return str(caught.exception)

    def tweeter(self, spec):
        """The compiled tweeter high-pass: its filters, and its step with the position in the pipeline."""
        graph = compile_graph(spec, '/unused')
        return ({k: v for k, v in graph['filters'].items() if k.startswith('tweeter_hp_')},
                [(i, s) for i, s in enumerate(graph['pipeline']) if any(n.startswith('tweeter_hp_') for n in s.get('names', []))])

    def test_apply_revert_and_apply_again_on_every_topology(self):
        left, right, bass = self.LEFT, self.RIGHT, self.BASS
        for name, spec, filters, expected in (
                ('legacy 2.0', dict(DEFAULT), {'left': left, 'right': right}, {'left': left, 'right': right, 'sub': []}),
                ('legacy 2.1', SUB, {'left': left, 'right': right, 'sub': bass}, {'left': left, 'right': right, 'sub': bass}),
                ('2.0', self.TWO, {'left': left, 'right': right, 'sub': []}, {'main_left': left, 'main_right': right}),
                ('2.1', self.ONE_SUB, {'left': left, 'right': right, 'sub': bass},
                 {'main_left': left, 'main_right': right, 'sub_1': bass}),
                ('2.2', self.DUAL, {'left': left, 'right': right, 'sub': bass},
                 {'main_left': left, 'main_right': right, 'sub_1': bass, 'sub_2': bass}),
                ('bi-amp', self.BIAMP, {'left': left, 'right': right},
                 {'high_left': left, 'high_right': right, 'low_left': left, 'low_right': right})):
            with self.subTest(name):
                before = self.on(spec, **filters)
                result = self.run_op('apply_direct')
                self.assertEqual(result['transaction']['state'], 'accepted_for_next_play')
                applied = copy.deepcopy(self.spec())
                self.assertEqual(applied, {**before, 'correction': expected})  # nothing else moved
                self.assertEqual(applied.get('crossover'), before.get('crossover'))
                self.assertEqual(self.tweeter(applied), self.tweeter(before))
                self.assertEqual(len(self.tweeter(applied)[1]), name == 'bi-amp')
                last = compile_graph(applied, '/unused')['pipeline'][-1]
                self.assertEqual((last['names'], [n + 1 for n in last['channels']]), ([LIMITER], self.worker.outputs))
                self.fails('apply_direct', 'transaction_active')

                self.ok(self.tools, 'dsp_revert')
                self.assertEqual(self.spec(), before)
                shown = self.run_op('get')['transaction']
                self.assertEqual((shown['state'], shown['rolled_back_by'], shown['rollback_revision']),
                                 ('rolled_back', 'worker_revert', self.worker.configurations.state['revision']))
                self.assertEqual(self.app.sessions[self.SID]['correction_transaction']['state'], 'accepted_for_next_play')
                self.assertEqual(self.run_op('apply_direct')['transaction']['state'], 'accepted_for_next_play')
                self.assertEqual(self.spec(), applied)
                self.assertEqual(self.run_op('rollback')['transaction']['state'], 'rolled_back')
                self.assertEqual(self.spec(), before)

    def test_rollback_after_a_worker_revert_changes_nothing(self):
        self.on(self.BIAMP, left=self.LEFT)
        self.run_op('apply_direct')
        self.ok(self.tools, 'dsp_revert')
        state = copy.deepcopy(self.worker.configurations.state)
        for _ in range(2):
            self.assertEqual(self.run_op('rollback')['transaction']['rolled_back_by'], 'worker_revert')
        self.assertEqual(self.worker.configurations.state, state)
        self.assertEqual(self.app.sessions[self.SID]['correction_transaction']['state'], 'rolled_back')

    def test_another_configuration_supersedes_the_correction(self):
        self.on(self.DUAL, left=self.LEFT)
        self.run_op('apply_direct')
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-3)
        self.assertEqual(self.run_op('get')['transaction']['state'], 'superseded')
        self.fails('rollback', 'correction_stale')
        self.fails('apply_direct', 'uncorrected_baseline_required')  # the old cuts are still active
        self.ok(self.tools, 'dsp_eq_set', channel='mains', filters=[])
        self.assertEqual(self.run_op('apply_direct')['transaction']['state'], 'accepted_for_next_play')
        self.assertEqual(self.spec()['correction']['main_left'], self.LEFT)

    def test_a_channel_without_a_speaker_is_refused_not_dropped(self):
        for spec in (dict(DEFAULT), self.TWO, self.BIAMP):
            self.on(spec, left=self.LEFT, right=self.RIGHT, sub=self.BASS)
            self.assertIn('sub', self.fails('apply_direct', 'channel_not_routed'))
            self.assertNotIn('correction_transaction', self.app.sessions[self.SID])

    def test_refusals(self):
        self.on(self.DUAL, left=[], right=[], sub=[])
        self.fails('apply_direct', 'no_useful_cut')
        self.on(self.DUAL, left=self.LEFT, sub=[dict(CUT, freq=400), dict(CUT, gain=1)])
        reasons = self.fails('apply_direct', 'correction_not_supported')
        self.assertIn('400 Hz', reasons)
        self.assertIn('boost', reasons)
        self.on(self.BIAMP, left=self.LEFT)
        self.policy(hardware_apply=True, protection={**audio_tuning.default_tuning()['protection'], 'tweeter_highpass_hz': 3000})
        self.assertIn('tweeter_highpass_hz', self.fails('apply_direct', 'correction_not_supported'))
        for broken in ({**self.TWO, 'layout': '7.1'}, {**self.TWO, 'layout': None}, {'outputs': {}}, {**self.TWO, 'headroom_db': 0}):
            with patch.object(audio_public, 'request', return_value={'revision': 1, 'configuration': broken, 'protection': None}):
                self.fails('apply_direct', 'layout_not_supported')


@unittest.skipIf(application is None, 'dashboard packages are not installed')
class Wiring(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        environ = patch.dict(os.environ, {'GARAGE_DEPLOYMENT_MODE': 'docker',
                                          'GARAGE_AUDIO_CONTROL_SOCKET': holder.name + '/none.sock'})
        environ.start(); self.addCleanup(environ.stop)
        for name in ('GARAGE_MA_TOKEN', 'GARAGE_MA_TOKEN_FILE', 'MA_TOKEN_FILE', 'GARAGE_MA_PLAYER_ID'):
            os.environ.pop(name, None)
        self.app = application.Application(holder.name + '/state')

    def test_tools_are_operator_operations_and_old_contracts_hold(self):
        published = self.app.execute('capabilities', {})['result']['operations']
        self.assertLessEqual(set(REGISTRY.names()), set(published))
        self.assertFalse(set(REGISTRY.names()) & application.VIEWER_OPERATIONS)
        room = self.app.execute('room_create', {'name': 'Garage'})
        self.assertTrue(room['ok'], room)
        self.assertEqual(self.app.execute('room_get', {'id': room['result']['id']})['result']['name'], 'Garage')
        self.assertEqual(self.app.execute('playback_play', {})['error']['code'], 'ma_not_configured')
        self.assertEqual(self.app.execute('audio_volume_set', {'level': 101})['error']['code'], 'out_of_range')
        self.assertEqual(self.app.execute('audio_sub_trim_set', {'trim_db': -3})['error']['code'], 'audio_unavailable')
        self.assertEqual(self.app.execute('playback.play', {'player_id': 'x'})['error']['code'], 'attended_authority_required')

    def test_forwarded_schemas_match_the_operations(self):
        def fields(schema):
            return set(schema.get('properties', {})), set(schema.get('required', []))
        for spec in REGISTRY:
            if spec.handler_key.startswith(OPERATION):
                self.assertEqual(fields(spec.input_schema),
                                 fields(application.OPERATION_SCHEMAS[spec.handler_key[len(OPERATION):]]), spec.name)
        annotation = lambda s: fields(s['properties']['annotations']['items'])
        self.assertEqual(annotation(REGISTRY.get('room_annotate').input_schema),
                         annotation(application.OPERATION_SCHEMAS['rooms.annotate']))
        self.assertEqual(fields(REGISTRY.get('measurement_import').input_schema['properties']['metadata']),
                         fields(application.METADATA_SCHEMA))


if __name__ == '__main__':
    unittest.main()
