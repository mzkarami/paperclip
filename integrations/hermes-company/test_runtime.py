"""Synthetic module boundaries exercise the whole runner, not native Hermes."""
import contextlib
import copy
import json
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from test_runner import b, env, opener


class Runtime(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.policy = copy.deepcopy(b.POLICY)
        for key in ('companyHome', 'runtimeSource', 'bootstrapHome', 'runRoot', 'receiptPath'):
            self.policy[key] = str(self.root / key)
        self.company = Path(self.policy['companyHome'])
        (self.company / 'skills').mkdir(parents=True)
        (self.company / 'skills' / 'SKILL.md').write_text('Synthetic company skill')
        self.raw = {'mcp_servers': {'knowledge': {}, 'business': {}},
                    'auth': {'shared_codex_auth_file': str(self.root / 'shared' / 'auth.json')}}
        (self.company / 'config.yaml').write_text(json.dumps(self.raw))
        self.addCleanup(patch.stopall)
        patch.object(b, 'POLICY', self.policy).start()

    def test_operator_config_and_rejections(self):
        file = self.root / 'operator.json'
        file.write_text(json.dumps(self.policy))
        file.chmod(0o600)
        self.assertEqual(b.load_policy(str(file)), self.policy)
        for key, value in [('companyId', 'invalid'), ('apiBase', 'https://user@example.invalid'),
                           ('apiBase', 'https://example.invalid/api'), ('apiAliases', []),
                           ('mcpMinima', {}), ('mcpMinima', {'knowledge': 0}),
                           ('receiptTools', []), ('receiptTools', ['mcp__other__read']),
                           ('runRoot', 'relative'), ('maxTurns', 20),
                           ('timeoutSeconds', 300), ('companyEnv', ['PAPERCLIP_API_KEY'])]:
            with self.subTest(key=key, value=value):
                file.write_text(json.dumps(dict(self.policy, **{key: value})))
                with self.assertRaises(b.BridgeError): b.load_policy(str(file))
        file.chmod(0o666)
        with self.assertRaises(b.BridgeError): b.load_policy(str(file))
        with self.assertRaises(b.BridgeError): b.load_policy(None)

    def test_projection_preserves_auth_and_enforces_mcp(self):
        cfg = b.projection(self.raw, self.root, str(self.root), ['PAPERCLIP_API_KEY'])
        self.assertEqual(cfg['auth'], self.raw['auth'])
        self.assertEqual(cfg['fallback_providers'], [])
        self.assertFalse(cfg['memory']['memory_enabled'])
        self.assertEqual(cfg['terminal']['env_passthrough'], ['PAPERCLIP_API_KEY'])
        self.raw['mcp_servers']['business']['enabled'] = False
        with self.assertRaises(b.BridgeError): b.projection(self.raw, self.root, '', [])

    def test_arguments_and_version(self):
        for argv in [['chat', '-q', 'x', '--resume', 'old'], ['chat', '-q', 'x', '--max-turns', '0'],
                     ['chat', '-q', 'x', '--max-turns', '-1'], ['chat', '-q', 'x', '--provider', 'other'],
                     ['chat', '-q', 'x', '--model', 'other'], ['chat']]:
            with self.assertRaises(b.BridgeError): b.parse(argv)
        result = subprocess.run([sys.executable, str(Path(b.__file__)), '--version'],
                                capture_output=True, text=True, env={'PATH': os.environ['PATH']})
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), 'paperclip-hermes-company 1')

    def test_turn_budget_delegates_to_native_unless_explicit(self):
        self.assertIsNone(b.parse(['chat', '-q', 'x']).max_turns)
        for limit in (1, 7, 20, 50, 1000, 1200):
            with self.subTest(limit=limit):
                self.assertEqual(b.parse(['chat', '-q', 'x', '--max-turns', str(limit)]).max_turns, limit)
        for invalid in ('0', '-1', '1.5', 'true', 'invalid'):
            with self.subTest(invalid=invalid), self.assertRaises(b.BridgeError):
                b.parse(['chat', '-q', 'x', '--max-turns', invalid])

    def test_main_uses_outer_supervision_without_alarm(self):
        for failure in (False, True):
            with self.subTest(failure=failure), patch.object(b, 'load_policy', return_value=self.policy), \
                    patch.object(b, 'run', side_effect=KeyboardInterrupt if failure else None, return_value='done'), \
                    patch.object(b.signal, 'signal') as handler, patch.object(b.signal, 'alarm') as alarm, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(b.main(['chat', '-q', 'x']), 1 if failure else 0)
                handler.assert_called_once_with(b.signal.SIGTERM, b.terminate)
                alarm.assert_not_called()
        with self.assertRaises(KeyboardInterrupt):
            b.terminate(b.signal.SIGTERM, None)

    def exercise(self, *, incomplete=False, readiness=False, max_turns: int | None = 7, interrupted=False):
        modules = {}
        homes, agents, shutdowns, resolved = [], [], [], []
        def module(name, **values):
            obj = ModuleType(name)
            obj.__dict__.update(values)
            modules[name] = obj
        def save_config(cfg):
            home = Path(os.environ['HERMES_HOME'])
            homes.append(home)
            (home / 'config.json').write_text(json.dumps(cfg))
        def load_config():
            return json.loads((Path(os.environ['HERMES_HOME']) / 'config.json').read_text())
        def resolve(*args, **kwargs):
            resolved.append(True)
            return {'provider': 'openai-codex', 'api_mode': 'codex_responses', 'api_key': 'synthetic-provider-secret'}, None
        outer = self
        class Agent:
            def __init__(self, tool_progress_callback=None, **kw):
                self.callback = tool_progress_callback
                self.closed = False
                agents.append(self)
                if max_turns is None:
                    outer.assertNotIn('max_iterations', kw)
                else:
                    outer.assertEqual(kw['max_iterations'], max_turns)
                outer.assertTrue({'knowledge', 'business'} <= set(kw['enabled_toolsets']))
                outer.assertFalse((Path(os.environ['HERMES_HOME']) / 'auth.json').exists())
            def run_conversation(self, query):
                if interrupted:
                    b.terminate(b.signal.SIGTERM, None)
                for name in b.POLICY['receiptTools']:
                    self.callback('tool.completed', name, is_error=False, result='private-content')
                return {'completed': not incomplete, 'final_response': 'synthetic-provider-secret synthetic-secret done'}
            def close(self):
                self.closed = True
        module('hermes_bootstrap')
        module('hermes_yaml', safe_load=json.loads)
        module('hermes_constants', set_hermes_home_override=lambda home: home, reset_hermes_home_override=lambda token: None)
        module('dotenv', dotenv_values=lambda path: {'EXAMPLE_CONNECTOR_TOKEN': 'synthetic-connector-secret', 'IGNORED_SECRET': 'excluded'})
        module('hermes_cli')
        module('hermes_cli.config', save_config=save_config, load_config=load_config)
        module('agent')
        module('agent.secret_scope', set_secret_scope=lambda *a, **k: object(), reset_secret_scope=lambda token: None,
               set_multiplex_context=lambda value: object(), reset_multiplex_context=lambda token: None)
        module('tools')
        module('tools.env_passthrough', is_env_passthrough=lambda key: key in load_config()['terminal']['env_passthrough'])
        module('tools.mcp_tool_discovery', discover_mcp_tools=lambda **kw: None,
               get_mcp_status=lambda: [{'name': n, 'connected': True, 'tools': count} for n, count in self.policy['mcpMinima'].items()])
        module('tools.mcp_tool_lifecycle', shutdown_mcp_servers=lambda: shutdowns.append(True))
        module('run_agent', AIAgent=Agent)
        module('hermes_cli.runtime_provider', resolve_runtime_with_fallback=resolve)
        module('hermes_cli.tools_config', _get_platform_tools=lambda *args: ['terminal'])
        module('hermes_cli.oneshot', _oneshot_clarify_callback=lambda *args: None)
        verify = b.verify_identity
        with patch.dict(sys.modules, modules), patch.object(b, 'silent', contextlib.nullcontext), patch.object(b, 'verify_identity', side_effect=lambda e: verify(e, opener(e))):
            for _ in range(2):
                with patch.dict(os.environ, env(), clear=True), patch.object(sys, 'path', list(sys.path)):
                    budget = [] if max_turns is None else ['--max-turns', str(max_turns)]
                    args = b.parse(['readiness'] if readiness else ['chat', '-q', 'synthetic', '--require-read-receipts', *budget])
                    if interrupted:
                        with self.assertRaises(KeyboardInterrupt): b.run(args)
                    elif incomplete:
                        with self.assertRaises(b.BridgeError): b.run(args)
                    else:
                        answer = b.run(args)
                        self.assertNotIn('synthetic-secret', answer)
                        self.assertNotIn('synthetic-provider-secret', answer)
                    self.assertNotIn('IGNORED_SECRET', os.environ)
        self.assertEqual(len(homes), 2)
        self.assertNotEqual(homes[0], homes[1])
        self.assertTrue(all(not home.exists() for home in homes))
        self.assertEqual(len(shutdowns), 2)
        self.assertTrue(all(agent.closed for agent in agents))
        if readiness:
            self.assertEqual(resolved, [])
            self.assertEqual(agents, [])
            self.assertFalse(json.loads(answer)['model_called'])
        else:
            receipts = list(Path(self.policy['receiptPath']).glob('*.jsonl'))
            self.assertEqual(len(receipts), 2)
            self.assertTrue(all('private-content' not in path.read_text() for path in receipts))

    def test_native_default_constructor_budget(self):
        self.exercise(max_turns=None)

    def test_stock_constructor_budget(self):
        self.exercise(max_turns=1000)

    def test_outer_termination_cleans_resources(self):
        self.exercise(interrupted=True)

    def test_two_runs_isolated_and_cleaned(self):
        self.exercise()

    def test_failure_cleans_home_and_native_resources(self):
        self.exercise(incomplete=True)

    def test_readiness_does_not_resolve_auth_or_call_model(self):
        self.exercise(readiness=True)


if __name__ == '__main__':
    unittest.main()
