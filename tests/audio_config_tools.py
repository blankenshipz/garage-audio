"""The agent's audio tools share the registry's schemas and dispatch. Scripted provider, no network."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio.agent_harness import AgentFailure
from garage_audio.agent_runtime import Call, Reply, Run, ToolLoop
from garage_audio.application import Application
from garage_audio.capability_registry import REGISTRY

NAMES = ('audio_preset_list', 'audio_crossover_set', 'audio_sub_trim_set', 'dsp_status',
         'dsp_eq_set', 'dsp_filters_apply', 'dsp_revert')


class ToolsTests(unittest.TestCase):
    def test_exact_schemas_and_shared_dispatch(self):
        offered = {tool['name']: tool['input_schema'] for tool in REGISTRY.anthropic_tools()}
        for name in NAMES:
            self.assertEqual(offered[name], REGISTRY.get(name).input_schema)
            self.assertIs(offered[name]['additionalProperties'], False)
        seen, replies = [], [Reply(calls=[Call('one', 'dsp_status', {})]), Reply(text='Done')]

        def execute(operation, args):
            seen.append((operation, args))
            return {'ok': True, 'result': {}, 'error': None}
        loop = ToolLoop(lambda items, final, run: replies.pop(0), execute, Run('session'))
        self.assertEqual(loop([{'role': 'user', 'content': 'status'}]), 'Done')
        self.assertEqual(seen, [('dsp_status', {})])

    def test_provider_runs_outside_the_application_lock(self):
        with tempfile.TemporaryDirectory() as root:
            application = Application(root)
            environ = {'GARAGE_AGENT_API_KEY': 'sk-ant-synthetic-not-a-key'}
            calls = []

            def provider(items, final, run):
                calls.append(application.lock._is_owned())
                raise AgentFailure('agent_provider_error', 'Scripted failure')
            harness = application.agent_harness
            with patch.object(harness, 'environ', environ), \
                    patch.object(harness, 'provider_factory', lambda *_args, **_kwargs: provider):
                session = application.execute('agent.session.create', {})['result']
                result = application.execute('agent.run', {'id': session['id'], 'expected_version': session['version'],
                                                          'message': 'Inspect configuration'})
            self.assertEqual(result['error']['code'], 'agent_provider_error', result)
            self.assertEqual(calls, [False])


if __name__ == '__main__':
    unittest.main()
