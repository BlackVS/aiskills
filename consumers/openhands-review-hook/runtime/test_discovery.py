import json
import os
import tempfile
from pathlib import Path
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler
from review_control import LocalHTTPServer
from unittest.mock import patch

from canvas_discovery import api_models, acp_models, session_models, probe, server_environment, split_codex_model, effort_options, normalize_effort, profile_name, _stem, bare_model, model_string, effort_body
from reasoning_profiles import block


class DiscoveryTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix', 'server_environment resolves container (POSIX) paths')
    def test_server_environment_uses_running_cipher_and_rejects_ambiguity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            process = root / '11'; process.mkdir(); (process / 'cwd').mkdir()
            (process / 'cmdline').write_bytes(b'openhands-agent-server\0--port\018000')
            (process / 'environ').write_bytes(b'OH_SECRET_KEY=test-only-secret\0OH_PERSISTENCE_DIR=/tmp/test-store\0UNRELATED_SECRET=do-not-copy')
            config = server_environment(root)
            self.assertEqual(config['OH_SECRET_KEY'], 'test-only-secret')
            self.assertEqual(config['OH_PERSISTENCE_DIR'], '/tmp/test-store')
            self.assertNotIn('UNRELATED_SECRET', config)
            self.assertEqual(set(config), {'OH_SECRET_KEY', 'OH_PERSISTENCE_DIR'}, 'no config-file path: the SDK has none')
            (process / 'environ').write_bytes(b'OH_SECRET_KEY=test-only-secret\0OH_PERSISTENCE_DIR=store\0OPENHANDS_AGENT_SERVER_CONFIG_PATH=/x.json')
            config = server_environment(root)
            self.assertEqual(config['OH_PERSISTENCE_DIR'], str((process / 'cwd').resolve() / 'store'), 'a relative store root is the process cwd\'s')
            self.assertNotIn('OPENHANDS_AGENT_SERVER_CONFIG_PATH', config)
            (process / 'environ').write_bytes(b'OH_SECRET_KEY=test-only-secret')
            self.assertEqual(server_environment(root), {'OH_SECRET_KEY': 'test-only-secret'}, 'without a store root the SDK default applies')
            (process / 'environ').write_bytes(b'OH_PERSISTENCE_DIR=/tmp/test-store')
            with self.assertRaises(ValueError): server_environment(root)
            (process / 'environ').write_bytes(b'OH_SECRET_KEY=one')
            second = root / '23'; second.mkdir(); (second / 'cwd').mkdir()
            (second / 'cmdline').write_bytes(b'openhands-agent-server\0')
            (second / 'environ').write_bytes(b'OH_SECRET_KEY=two')
            with self.assertRaises(ValueError): server_environment(root)

    def test_stores_take_the_cipher_from_the_server_configuration_of_either_sdk(self):
        # SDK < 1.66 has get_default_config; SDK 1.66 (agent-canvas 1.48.0) has only load_config
        import sys
        from types import ModuleType, SimpleNamespace
        from canvas_discovery import stores
        settings = SimpleNamespace(cipher=object())
        persistence = ModuleType('openhands.agent_server.persistence')
        persistence.get_provider_connections_store = lambda: 'connections'
        persistence.get_llm_profile_store = lambda: 'profiles'
        for shape in ('get_default_config', 'load_config', 'both'):
            config = ModuleType('openhands.agent_server.config')
            if shape in ('get_default_config', 'both'):
                config.get_default_config = lambda: settings
            if shape in ('load_config', 'both'):
                config.load_config = (lambda: self.fail('load_config used where get_default_config exists')) if shape == 'both' else (lambda: settings)
            modules = {'openhands.agent_server.config': config, 'openhands.agent_server.persistence': persistence}
            with self.subTest(shape=shape), patch.dict(sys.modules, modules):
                self.assertEqual(stores(), (settings.cipher, 'connections', 'profiles'))
        config = ModuleType('openhands.agent_server.config')  # neither: the helper fails, never runs without the cipher
        with patch.dict(sys.modules, {'openhands.agent_server.config': config, 'openhands.agent_server.persistence': persistence}):
            self.assertRaises(ImportError, stores)

    def test_acp_config_and_legacy_model_lists(self):
        self.assertEqual(session_models({'configOptions': [{'id': 'model', 'options': [
            {'value': 'one', 'name': 'One'}, {'name': 'Group', 'options': [{'value': 'two', 'name': 'Two'}]}]}]}),
            [{'id': 'one', 'label': 'One'}, {'id': 'two', 'label': 'Two'}])
        self.assertEqual(session_models({'models': {'availableModels': [{'modelId': 'three', 'name': 'Three'}]}}),
            [{'id': 'three', 'label': 'Three'}])
        with self.assertRaises(ValueError): session_models({})
        # an adapter that also lists each model at each of its efforts says which efforts a model takes
        both = session_models({'configOptions': [{'id': 'model', 'options': [{'value': 'one', 'name': 'One'}, {'value': 'two', 'name': 'Two'}]},
                                                 {'id': 'reasoning_effort', 'options': [{'value': 'low'}, {'value': 'ultra'}]}],
                               'models': {'availableModels': [{'modelId': 'one[low]'}, {'modelId': 'one[ultra]'}, {'modelId': 'one[ultra]'},
                                                              {'modelId': 'other[low]'}, {'modelId': 'two'}, {'modelId': 'two[1m]'}, {'modelId': 5}, {}, 'two[low]', None]}})
        self.assertEqual(both, [{'id': 'one', 'label': 'One', 'efforts': ['low', 'ultra']}, {'id': 'two', 'label': 'Two'}])
        for odd in (None, [], 'x', True, {'availableModels': None}, {'availableModels': True}, {'availableModels': {'modelId': 'one[low]'}}):  # a list that is not the expected shape changes nothing
            self.assertEqual(session_models({'configOptions': [{'id': 'model', 'options': [{'value': 'one', 'name': 'One'}]}], 'models': odd}),
                             [{'id': 'one', 'label': 'One'}])

    def test_discovery_gives_each_account_model_the_efforts_the_app_can_save(self):
        import canvas_discovery
        async def advertised(binary):
            return [{'id': 'wide', 'label': 'Wide', 'efforts': ['ultra', 'hyper', 'low', 'max']}, {'id': 'none', 'label': 'None', 'efforts': []},
                    {'id': 'plain', 'label': 'Plain'}]
        rows = {'providers': [{'id': 'acp:codex'}, {'id': 'acp:claude-code'}]}
        with patch('canvas_discovery.inventory', return_value=rows), patch('canvas_discovery.shutil.which', return_value='/usr/bin/adapter'), \
             patch('canvas_discovery.acp_models', side_effect=advertised):
            codex = canvas_discovery.discover('acp:codex')['models']
            claude = canvas_discovery.discover('acp:claude-code')['models']
        # the app's own order, only what it can save; a model with no list stays without one
        self.assertEqual(codex, [{'id': 'wide', 'label': 'Wide', 'efforts': ['low', 'max', 'ultra']}, {'id': 'none', 'label': 'None', 'efforts': []},
                                 {'id': 'plain', 'label': 'Plain'}])
        self.assertTrue(all('efforts' not in row for row in claude), 'a provider without an effort choice gets no per-model list')

    def test_provider_discovery_and_redirect_does_not_forward_key(self):
        received = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                received.append((self.path, self.headers.get('Authorization')))
                if self.path == '/redirect/models':
                    self.send_response(302)
                    self.send_header('Location', '/stolen')
                    self.end_headers()
                else:
                    self.send_response(200); self.end_headers()
                    self.wfile.write(json.dumps({'data': [{'id': 'b'}, {'id': 'a'}, {'id': 'b'}]}).encode())
        server = LocalHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        try:
            self.assertEqual([m['id'] for m in api_models(url, 'test-secret')], ['a', 'b'])
            with self.assertRaises(urllib.error.HTTPError): api_models(url + '/redirect', 'test-secret')
            self.assertEqual(received, [('/models', 'Bearer test-secret'), ('/redirect/models', 'Bearer test-secret')])
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_probe_reports_safe_errors_without_provider_body(self):
        import io
        for code, text in [(401, 'Authentication rejected'), (403, 'Authentication rejected'), (429, 'rate-limiting'), (302, 'redirects'), (404, 'not found')]:
            error = urllib.error.HTTPError('https://example.com', code, 'secret body', {}, io.BytesIO(b'private-token'))
            with patch('canvas_discovery.api_models', side_effect=error):
                result = probe({'base_url': 'https://example.com', 'api_key': 'private-token'})
            self.assertFalse(result['ok'])
            self.assertIn(text, result['message'])
            self.assertNotIn('private-token', json.dumps(result))
            self.assertNotIn('secret body', json.dumps(result))
        with patch('canvas_discovery.api_models', return_value=[]):
            self.assertFalse(probe({'base_url': 'https://example.com', 'api_key': 'key'})['ok'])

    def test_probe_existing_and_unsaved_connections_are_read_only(self):
        from types import SimpleNamespace
        models = [{'id': 'one', 'label': 'One'}]
        with patch('canvas_discovery.discover', return_value={'models': models}):
            self.assertEqual(probe({'provider': 'connection:one'}), {'ok': True, 'models': models})
        with patch('canvas_discovery.api_models', return_value=models) as query:
            self.assertTrue(probe({'base_url': 'https://example.com', 'api_key': 'new-key'})['ok'])
            query.assert_called_with('https://example.com', 'new-key')
            connection = SimpleNamespace(api_key_value=lambda: 'saved-key', base_url='https://provider.example/v1',
                                         provider='custom')
            cipher, opened = object(), []
            def get(name, cipher=None):
                opened.append((name, cipher))
                return connection
            with patch('canvas_discovery.stores') as stores:
                stores.return_value = (cipher, SimpleNamespace(get=get), None)
                # The same origin, another path: the saved key may be reused.
                self.assertTrue(probe({'provider': 'connection:one', 'base_url': 'https://Provider.example:443/v2'})['ok'])
                query.assert_called_with('https://Provider.example:443/v2', 'saved-key', 'openai')
                self.assertTrue(probe({'provider': 'connection:one', 'base_url': 'https://other.example', 'api_key': 'replacement'})['ok'])
                query.assert_called_with('https://other.example', 'replacement', 'openai')
            self.assertEqual(opened, [('one', cipher)] * 2, 'the connection is opened by name with the server cipher')

    def test_probe_refuses_other_shapes_and_reports_timeouts_and_failures_safely(self):
        import asyncio
        with patch('canvas_discovery.api_models') as query, patch('canvas_discovery.discover') as discover:
            for request in [None, [], {}, {'provider': ''}, {'provider': 7}, {'base_url': 'https://example.com'},
                            {'base_url': 'https://example.com', 'api_key': ''}, {'api_key': 'key'},
                            {'provider': 'connection:one', 'api_key': 'key'},
                            {'base_url': 'https://example.com', 'api_key': 'key', 'extra': 'x'}]:
                with self.subTest(request=request):
                    self.assertEqual(probe(request), {'ok': False, 'message': 'Could not discover models. Check the endpoint, token, or account login.'})
            query.assert_not_called(); discover.assert_not_called()
        for error in [TimeoutError(), asyncio.TimeoutError()]:
            with self.subTest(error=type(error)), patch('canvas_discovery.api_models', side_effect=error):
                self.assertEqual(probe({'base_url': 'https://example.com', 'api_key': 'key'}),
                                 {'ok': False, 'message': 'Connection timed out. Try again or check the endpoint.'})
        with patch('canvas_discovery.api_models', side_effect=RuntimeError('private-token in a provider body')):
            result = probe({'base_url': 'https://example.com', 'api_key': 'private-token'})
        self.assertEqual(result, {'ok': False, 'message': 'Could not discover models. Check the endpoint, token, or account login.'})

    def test_probe_never_sends_a_saved_key_to_another_origin(self):
        from types import SimpleNamespace
        cases = {'custom': ('https://provider.example/v1', ['https://other.example/v1', 'http://provider.example/v1',
                                                           'https://provider.example:8443/v1', 'https://provider.example.evil/v1',
                                                           'https://sub.provider.example/v1']),
                 'openai': (None, ['https://api.openai.com.evil/v1', 'http://api.openai.com/v1'])}
        for kind, (stored, elsewhere) in cases.items():
            connection = SimpleNamespace(api_key_value=lambda: 'saved-key', base_url=stored, provider=kind)
            with patch('canvas_discovery.stores') as stores, patch('canvas_discovery.api_models', return_value=[]) as query:
                stores.return_value = (None, SimpleNamespace(get=lambda *a, **kw: connection), None)
                for url in elsewhere:
                    with self.subTest(kind=kind, url=url):
                        result = probe({'provider': 'connection:one', 'base_url': url})
                        self.assertFalse(result['ok'])
                        self.assertIn('Enter the API token', result['message'])
                        self.assertNotIn('saved-key', json.dumps(result))
                query.assert_not_called()
        # A connection without a stored endpoint never lends its token, not even to an invalid URL.
        connection = SimpleNamespace(api_key_value=lambda: 'saved-key', base_url=None, provider='custom')
        with patch('canvas_discovery.stores') as stores, patch('canvas_discovery.api_models') as query:
            stores.return_value = (None, SimpleNamespace(get=lambda *a, **kw: connection), None)
            self.assertIn('Enter the API token', probe({'provider': 'connection:one', 'base_url': 'not a url'})['message'])
            query.assert_not_called()
        # OpenAI's default endpoint is the stored one when a connection has no URL.
        connection = SimpleNamespace(api_key_value=lambda: 'saved-key', base_url=None, provider='openai')
        with patch('canvas_discovery.stores') as stores, patch('canvas_discovery.api_models', return_value=[{'id': 'm', 'label': 'm'}]) as query:
            stores.return_value = (None, SimpleNamespace(get=lambda *a, **kw: connection), None)
            self.assertTrue(probe({'provider': 'connection:one', 'base_url': 'https://api.openai.com/v1'})['ok'])
            query.assert_called_with('https://api.openai.com/v1', 'saved-key', 'openai')

    def test_an_anthropic_connection_is_asked_for_its_models_in_anthropics_own_shape(self):
        received = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                received.append((self.path, self.headers.get('x-api-key'), self.headers.get('anthropic-version'),
                                 self.headers.get('Authorization')))
                if self.path.startswith('/redirect/'):
                    self.send_response(302); self.send_header('Location', '/stolen'); self.end_headers()
                else:
                    self.send_response(200); self.end_headers()
                    self.wfile.write(json.dumps({'data': [{'id': 'claude-b', 'type': 'model'}, {'id': 'claude-a'}], 'has_more': False}).encode())
        server = LocalHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        try:
            # the base URL is the host, as Canvas stores it; one that already ends in /v1 gets no second one
            for base in (url, url + '/', url + '/v1', url + '/v1/'):
                with self.subTest(base=base):
                    self.assertEqual([m['id'] for m in api_models(base, 'test-secret', 'anthropic')], ['claude-a', 'claude-b'])
            with self.assertRaises(urllib.error.HTTPError): api_models(url + '/redirect', 'test-secret', 'anthropic')
            self.assertEqual(received, [('/v1/models?limit=1000', 'test-secret', '2023-06-01', None)] * 4
                             + [('/redirect/v1/models?limit=1000', 'test-secret', '2023-06-01', None)],
                             'the key travels in x-api-key only, never as a bearer token, and never past a redirect')
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_an_anthropic_model_list_is_read_page_by_page_within_bounds(self):
        import canvas_discovery
        received, pages = [], {}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                received.append((self.path, self.headers.get('x-api-key'), self.headers.get('anthropic-version')))
                status, body = pages.get(self.path, (404, {}))
                self.send_response(status)
                if status == 302:
                    self.send_header('Location', '/stolen')
                self.end_headers()
                if status == 200:
                    self.wfile.write(json.dumps(body).encode())
        server = LocalHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        url = f'http://127.0.0.1:{server.server_port}'
        first, second = '/v1/models?limit=1000', '/v1/models?limit=1000&after_id=claude-b'
        try:
            # two pages: the second page's model is in the answer, asked of the same endpoint with the same headers
            pages.update({first: (200, {'data': [{'id': 'claude-b'}, {'id': 'claude-a'}], 'has_more': True, 'last_id': 'claude-b'}),
                          second: (200, {'data': [{'id': 'claude-c'}], 'has_more': False, 'last_id': 'claude-c'})})
            self.assertEqual([m['id'] for m in api_models(url, 'test-secret', 'anthropic')], ['claude-a', 'claude-b', 'claude-c'])
            self.assertEqual(received, [(first, 'test-secret', '2023-06-01'), (second, 'test-secret', '2023-06-01')])
            # a redirect on a later page is refused, not followed
            received.clear(); pages[second] = (302, {})
            with self.assertRaises(urllib.error.HTTPError): api_models(url, 'test-secret', 'anthropic')
            self.assertEqual([path for path, *_ in received], [first, second], 'nothing past the redirect')
            # `has_more` without a new `last_id` (none, empty, or the one just used) is refused, not looped on
            for last in (None, '', 'claude-b'):
                with self.subTest(last_id=last):
                    pages[second] = (200, {'data': [], 'has_more': True, 'last_id': last})
                    if last is None:
                        pages[first] = (200, {'data': [{'id': 'claude-a'}], 'has_more': True})
                    else:
                        pages[first] = (200, {'data': [{'id': 'claude-a'}], 'has_more': True, 'last_id': 'claude-b'})
                    with self.assertRaises(ValueError): api_models(url, 'test-secret', 'anthropic')
            # a list that always has more is cut at ANTHROPIC_MAX_PAGES requests and refused
            received.clear(); pages.clear()
            pages[first] = (200, {'data': [{'id': 'm0'}], 'has_more': True, 'last_id': 'm0'})
            for n in range(1, 20):
                pages[f'/v1/models?limit=1000&after_id=m{n - 1}'] = (200, {'data': [{'id': f'm{n}'}], 'has_more': True, 'last_id': f'm{n}'})
            with self.assertRaises(ValueError): api_models(url, 'test-secret', 'anthropic')
            self.assertEqual(len(received), canvas_discovery.ANTHROPIC_MAX_PAGES)
            # and the pages share one time budget: once it is spent, no further page is asked for
            received.clear()
            clock = iter([0, 0, 31])  # the deadline, the first page, the second page past the 30 s budget
            with patch('canvas_discovery._now', side_effect=lambda: next(clock)):
                with self.assertRaises(TimeoutError): api_models(url, 'test-secret', 'anthropic')
            self.assertEqual(len(received), 1)
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_an_anthropic_connection_is_tested_and_discovered_in_its_dialect(self):
        from types import SimpleNamespace
        import canvas_discovery
        from canvas_discovery import connection_dialect, connection_url
        anthropic = SimpleNamespace(id='a-1', api_key_value=lambda: 'saved-key', base_url='https://api.anthropic.com', provider='anthropic')
        self.assertEqual([connection_dialect(SimpleNamespace(provider=kind)) for kind in ('anthropic', 'openai', 'custom', None)],
                         ['anthropic', 'openai', 'openai', 'openai'])
        self.assertEqual(connection_dialect(SimpleNamespace()), 'openai')
        self.assertEqual(connection_url(SimpleNamespace(base_url=None, provider='anthropic')), 'https://api.anthropic.com')
        models = [{'id': 'claude-a', 'label': 'claude-a'}]
        with patch('canvas_discovery.stores') as stores, patch('canvas_discovery.api_models', return_value=models) as query:
            stores.return_value = ('cipher', SimpleNamespace(get=lambda *a, **kw: anthropic), None)
            # an edited URL on the same host, tested before it is saved
            self.assertEqual(probe({'provider': 'connection:a-1', 'base_url': 'https://api.anthropic.com/v1'}), {'ok': True, 'models': models})
            query.assert_called_with('https://api.anthropic.com/v1', 'saved-key', 'anthropic')
            with patch('canvas_discovery.inventory', return_value={'providers': [{'id': 'connection:a-1'}]}):
                self.assertEqual(canvas_discovery.discover('connection:a-1'), {'models': models})
            query.assert_called_with('https://api.anthropic.com', 'saved-key', 'anthropic')
            # an unsaved endpoint has no kind: it stays OpenAI-compatible
            probe({'base_url': 'https://api.anthropic.com', 'api_key': 'new-key'})
            query.assert_called_with('https://api.anthropic.com', 'new-key')

    def test_a_profile_on_an_anthropic_connection_is_read_back_without_its_prefix(self):
        import sys
        from types import ModuleType, SimpleNamespace
        from canvas_discovery import selections
        agents = {'review-claude-a-high.json': SimpleNamespace(name='review-claude-a-high', agent_kind='openhands', llm_profile_ref='review-claude-a-high',
                                                               enable_switch_llm_tool=False, tools=None),
                  'hetzner.json': SimpleNamespace(name='hetzner', agent_kind='openhands', llm_profile_ref='hetzner', enable_switch_llm_tool=False, tools=None)}
        llms = {'review-claude-a-high': SimpleNamespace(model='anthropic/claude-a', provider_connection_id='a-1', reasoning_effort='high'),
                # on an OpenAI-compatible connection an id may itself start with `anthropic/`: it stays whole
                'hetzner': SimpleNamespace(model='litellm_proxy/anthropic/claude-a', provider_connection_id='h-1', reasoning_effort='low')}
        connections = SimpleNamespace(list=lambda cipher=None: [SimpleNamespace(id='a-1', provider='anthropic'), SimpleNamespace(id='h-1', provider='custom')])
        acp = ModuleType('openhands.sdk.settings.acp_providers')
        acp.detect_acp_provider_by_command = lambda argv: None
        modules = {'openhands': ModuleType('openhands'), 'openhands.sdk': ModuleType('openhands.sdk'),
                   'openhands.sdk.settings': ModuleType('openhands.sdk.settings'), 'openhands.sdk.settings.acp_providers': acp}
        with patch.dict(sys.modules, modules), \
             patch('canvas_discovery.stores', return_value=('cipher', connections, SimpleNamespace(load=lambda name, cipher=None: llms[name]))), \
             patch('canvas_discovery.agent_store', return_value=SimpleNamespace(list=lambda: list(agents), load=agents.get)), \
             patch('canvas_discovery.generated_origins', return_value={}), patch('canvas_discovery.has_switch', return_value=False):
            result = selections()
        self.assertEqual(result['review-claude-a-high'], {'provider': 'connection:a-1', 'model': 'claude-a', 'effort': 'high', 'switch': False})
        self.assertEqual(result['hetzner']['model'], 'anthropic/claude-a')

    def test_a_new_profile_on_an_anthropic_connection_uses_litellms_anthropic_provider(self):
        import sys, types
        import canvas_discovery
        saved_llms, saved_agents = [], []
        class Store:
            def __init__(self, names=()): self.names = list(names)
            def list(self): return [n + '.json' for n in self.names]
            def save(self, name, llm, **kwargs): saved_llms.append((name, llm))
            def load(self, name, **kwargs):
                if name in existing: return existing[name]
                raise FileNotFoundError(name)
            def lock(self): return threading.Lock()
        existing = {}
        sdk = {name: types.ModuleType(name) for name in ['openhands', 'openhands.sdk', 'openhands.sdk.profiles', 'openhands.sdk.llm']}
        sdk['openhands.sdk.profiles'].validate_agent_profile = lambda payload: payload
        sdk['openhands.sdk.profiles'].save_profile_preserving_identity = lambda store, profile, **kw: saved_agents.append(profile)
        sdk['openhands.sdk.profiles'].OpenHandsAgentProfile = types.SimpleNamespace(model_fields={'enable_switch_llm_tool': None})
        sdk['openhands.sdk.llm'].LLM = lambda **kw: types.SimpleNamespace(**kw)
        anthropic = types.SimpleNamespace(base_url='https://api.anthropic.com', provider='anthropic')
        connections = types.SimpleNamespace(get=lambda source, cipher=None: anthropic)
        with patch.dict(sys.modules, sdk), \
             patch('canvas_discovery.discover', return_value={'models': [{'id': 'claude-a'}]}), \
             patch('canvas_discovery.selections', return_value={}), \
             patch('canvas_discovery.stores', return_value=('cipher', connections, Store())), \
             patch('canvas_discovery.agent_store', return_value=Store()):
            name = canvas_discovery.prepare({'provider': 'connection:a-1', 'model': 'claude-a', 'effort': 'high'})['profile']
        self.assertEqual(name, 'review-claude-a-high')
        (_, llm), = saved_llms
        self.assertEqual((llm.model, llm.provider_connection_id, llm.reasoning_effort, llm.litellm_extra_body),
                         ('anthropic/claude-a', 'a-1', 'high', {}), 'not the proxy prefix, and no effort copy in the extra body')
        self.assertEqual(saved_agents[0]['llm_profile_ref'], name)
        # the same choice again reuses that profile
        saved_llms.clear(); saved_agents.clear()
        existing.update({name: llm, 'agent': types.SimpleNamespace(llm_profile_ref=name)})
        known = {name: {'provider': 'connection:a-1', 'model': 'claude-a', 'effort': 'high', 'switch': False}}
        agents = Store([name]); agents.load = lambda n, **kw: types.SimpleNamespace(llm_profile_ref=name)
        with patch.dict(sys.modules, sdk), \
             patch('canvas_discovery.discover', return_value={'models': [{'id': 'claude-a'}]}), \
             patch('canvas_discovery.selections', return_value=known), \
             patch('canvas_discovery.stores', return_value=('cipher', connections, Store([name]))), \
             patch('canvas_discovery.agent_store', return_value=agents):
            self.assertEqual(canvas_discovery.prepare({'provider': 'connection:a-1', 'model': 'claude-a', 'effort': 'high'}), {'profile': name})
        self.assertEqual((saved_llms, saved_agents), ([], []))

    def test_pinned_adapter_reads_a_fixed_package_version(self):
        from canvas_discovery import pinned_adapter
        self.assertEqual(pinned_adapter('npx -y @agentclientprotocol/claude-agent-acp@0.76.0'),
                         ('@agentclientprotocol/claude-agent-acp', '0.76.0'))
        self.assertEqual(pinned_adapter('npx -y --package=@agentclientprotocol/claude-agent-acp@0.102.1-preview.1 claude-agent-acp'),
                         ('@agentclientprotocol/claude-agent-acp', '0.102.1-preview.1'))
        self.assertEqual(pinned_adapter('npx -y some-acp@2.0.0'), ('some-acp', '2.0.0'))
        for command in ('claude-agent-acp', '/usr/local/bin/claude-agent-acp', 'npx -y @agentclientprotocol/claude-agent-acp',
                        'npx -y @agentclientprotocol/claude-agent-acp@latest', 'agent --mail user@example.org', 'npx "unbalanced', '', None):
            with self.subTest(command=command):
                self.assertIsNone(pinned_adapter(command))  # no version, a tag, an address, unparsable

    def test_pin_warning_names_the_pin_and_the_command_to_use(self):
        from canvas_discovery import pin_warning
        warning = pin_warning('npx -y @agentclientprotocol/claude-agent-acp@0.76.0', 'claude-agent-acp')
        self.assertIn('pins @agentclientprotocol/claude-agent-acp 0.76.0', warning)
        self.assertTrue(warning.endswith('set its command to `claude-agent-acp` in Canvas'))
        self.assertNotIn('set its command', pin_warning('npx -y other-acp@1.0.0', None))
        self.assertIsNone(pin_warning('claude-agent-acp', 'claude-agent-acp'))

    def test_selections_warn_on_a_profile_whose_command_pins_its_adapter(self):
        import sys
        from types import ModuleType, SimpleNamespace
        from canvas_discovery import selections
        profiles = {
            'pinned.json': SimpleNamespace(name='pinned', agent_kind='acp', acp_server='custom', acp_model='fable',
                                           acp_command='npx -y @agentclientprotocol/claude-agent-acp@0.76.0'),
            'shim.json': SimpleNamespace(name='shim', agent_kind='acp', acp_server='custom', acp_model='fable',
                                         acp_command='claude-agent-acp'),
            'builtin.json': SimpleNamespace(name='builtin', agent_kind='acp', acp_server='codex', acp_model='gpt-6-astra/high',
                                            acp_command=None),
            # a profile's own effort field, set in the Canvas profile editor: it wins over the id's suffix, as in the SDK
            'own.json': SimpleNamespace(name='own', agent_kind='acp', acp_server='codex', acp_model='gpt-6-astra', acp_effort='ultra', acp_command=None),
            'both.json': SimpleNamespace(name='both', agent_kind='acp', acp_server='codex', acp_model='gpt-6-astra/low', acp_effort='max', acp_command=None),
            'odd.json': SimpleNamespace(name='odd', agent_kind='acp', acp_server='codex', acp_model='gpt-6-astra/low', acp_effort='turbo', acp_command=None),
            'claude.json': SimpleNamespace(name='claude', agent_kind='acp', acp_server='claude-code', acp_model='fable', acp_effort='high', acp_command=None),
        }
        agents = SimpleNamespace(list=lambda: list(profiles), load=profiles.get)
        acp = ModuleType('openhands.sdk.settings.acp_providers')
        acp.detect_acp_provider_by_command = lambda argv: SimpleNamespace(key='claude-code', binary_name='claude-agent-acp')
        modules = {'openhands': ModuleType('openhands'), 'openhands.sdk': ModuleType('openhands.sdk'),
                   'openhands.sdk.settings': ModuleType('openhands.sdk.settings'), 'openhands.sdk.settings.acp_providers': acp}
        with patch.dict(sys.modules, modules), patch('canvas_discovery.stores', return_value=(None, SimpleNamespace(list=lambda cipher=None: []), None)), \
             patch('canvas_discovery.agent_store', return_value=agents), patch('canvas_discovery.generated_origins', return_value={}):
            result = selections()
        self.assertEqual(result['pinned']['provider'], 'acp:claude-code')
        self.assertIn('pins @agentclientprotocol/claude-agent-acp 0.76.0', result['pinned']['warning'])
        self.assertNotIn('problem', result['pinned'], 'a pinned profile still runs: a warning, never a problem')
        self.assertEqual(result['shim'], {'provider': 'acp:claude-code', 'model': 'fable', 'effort': None, 'switch': False})
        self.assertNotIn('warning', result['builtin'])
        self.assertEqual(result['builtin']['effort'], 'high')
        self.assertEqual((result['own']['model'], result['own']['effort']), ('gpt-6-astra', 'ultra'))
        self.assertEqual((result['both']['model'], result['both']['effort']), ('gpt-6-astra', 'max'))
        self.assertEqual(result['odd']['effort'], 'low', 'a value the app cannot save is not shown as the choice')
        self.assertIsNone(result['claude']['effort'], 'the Claude account agent has no effort choice in the app')

    def test_the_app_shows_a_pin_warning_without_blocking_save(self):
        # The repository has no DOM harness for the app, so this holds its source to the contract:
        # Save is gated by validSelection(), which is "selectionProblems() finds nothing"; that reads the
        # blocking `data-warning` lines only; the pin warning goes to the role's own `data-advisory`
        # line and never into a `data-warning`.
        import re
        source = (Path(__file__).resolve().parent.parent / 'auto-reviews' / 'extension.js').read_text(encoding='utf-8')
        self.assertIn('const validSelection = () => selectionProblems().length === 0;', source)
        valid = re.search(r'function selectionProblems\(\) \{(.*?)\n    \}', source, re.S)[1]
        self.assertIn('data-warning', valid)
        self.assertNotIn('advisory', valid)
        for role in ('primary', 'secondary', 'fallback'):
            self.assertIn(f'<p data-warning="{role}" role="alert"></p><p data-advisory="{role}" role="status"></p>', source)
        blocking = re.search(r'\[data-warning="\$\{role\}"\]`\)\.textContent =\n(.*?);\n', source, re.S)[1]
        self.assertNotIn('current?.warning', blocking, 'the pin warning never fills a blocking line')
        advisory = re.search(r'\[data-advisory="\$\{role\}"\]`\)\.textContent =\n(.*?);\n', source, re.S)[1]
        self.assertIn('current?.warning', advisory)
        # every place that clears a role's blocking line on a new choice or a save clears its advisory too
        self.assertEqual(source.count('[data-advisory="${role}"]`).textContent = \'\''), 3)
        self.assertIn('[data-advisory="secondary"]\').textContent = \'\'', source)

    def test_the_app_says_why_save_is_unavailable(self):
        # Without a DOM harness, the source holds the contract: Save is disabled by exactly the
        # reasons the page lists, each reason is written as text, and the select at fault is marked.
        import re
        source = (Path(__file__).resolve().parent.parent / 'auto-reviews' / 'extension.js').read_text(encoding='utf-8')
        update = re.search(r'function updateSave\(\) \{(.*?)\n    \}', source, re.S)[1]
        self.assertIn('problems = selectionProblems(), valid = problems.length === 0', update)
        self.assertIn('save.disabled = busy || revision === undefined || !changed || !valid;', update)
        self.assertIn("setAttribute('aria-invalid', 'true')", update)
        self.assertIn("removeAttribute('aria-invalid')", update, 'a mark clears when the choice is fixed')
        self.assertIn('row.textContent = problem.text;', update)
        self.assertIn('problem.marks ||', update, 'a reason about several roles marks each of them')
        problems = re.search(r'function selectionProblems\(\) \{(.*?)\n    \}', source, re.S)[1]
        self.assertIn("group.map(role => roleNames[role]).join(' and ')", problems, 'identical choices are named by their roles')
        self.assertIn("marks: group.map(role => [role, 'Model'])", problems)
        self.assertIn('for (const role of roles) if (current[role]?.model) {', problems,
                      'roles without a model have their own reason and are never reported as the same choice')
        self.assertNotIn('innerHTML', update, 'a saved model name from the server is never parsed as markup')
        self.assertIn('<div data-blocked role="status" aria-live="polite" hidden>', source)
        # the entry for a saved model the provider no longer offers names that model for the reason line
        self.assertIn('lost.dataset.unadvertised = current;', source)
        self.assertIn('.auto-reviews select[aria-invalid=true] {border:2px solid var(--auto-reviews-error) !important;', source,
                      'the inline border of every select would hide the mark without !important')

    def test_inventory_rows_say_which_are_editable_and_carry_the_connection_id(self):
        from types import SimpleNamespace
        from canvas_discovery import inventory
        decrypted = []
        def key():  # the inventory has no use for a connection's key
            decrypted.append(1); return 'secret'
        connections = SimpleNamespace(list=lambda cipher=None: [SimpleNamespace(id='c-1', display_name='Mine', base_url='https://provider.example/v1', api_key_value=key)])
        profiles = SimpleNamespace(list_summaries=lambda: [{'name': 'legacy', 'api_key_set': True, 'base_url': 'https://legacy.example'}])
        with patch('canvas_discovery.stores', return_value=(object(), connections, profiles)), \
             patch('canvas_discovery.generated_origins', return_value={}), patch('canvas_discovery.selections', return_value={}), \
             patch('canvas_discovery.shutil.which', side_effect=lambda binary: '/usr/bin/' + binary if binary == 'codex-acp' else None), \
             patch('canvas_discovery.account_login', side_effect=lambda provider: {'state': 'present', 'expires': None, 'of': provider}):
            rows = {row['id']: row for row in inventory()['providers']}
        self.assertEqual(rows['acp:codex']['login'], {'state': 'present', 'expires': None, 'of': 'codex'})  # an account row says how its login stands
        self.assertFalse(any('login' in rows[other] for other in ('connection:c-1', 'profile:legacy')), 'an API provider has no login')
        self.assertEqual(set(rows), {'connection:c-1', 'profile:legacy', 'acp:codex'})
        self.assertEqual((rows['connection:c-1']['editable'], rows['connection:c-1']['connection_id']), (True, 'c-1'))
        for other in ('profile:legacy', 'acp:codex'):
            self.assertIs(rows[other]['editable'], False)
            self.assertNotIn('connection_id', rows[other])
        self.assertFalse(any('configured' in row for row in rows.values()), 'the unread flag is gone')
        self.assertEqual(decrypted, [], 'listing providers decrypts no key')

    def test_account_login_reads_presence_and_dates_and_never_a_token(self):
        from types import SimpleNamespace
        from canvas_discovery import account_login, inventory
        ACCESS, REFRESH, CODEX = 'access-token-SENTINEL-a1', 'refresh-token-SENTINEL-b2', 'codex-token-SENTINEL-c3'
        now, month = 1_800_000_000, 30 * 86400
        with tempfile.TemporaryDirectory() as tmp:
            claude, codex = Path(tmp, 'claude'), Path(tmp, 'codex')
            claude.mkdir(); codex.mkdir()
            def stored(oauth):
                (claude / '.credentials.json').write_text(json.dumps({'claudeAiOauth': oauth}))
            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(claude), 'CODEX_HOME': str(codex)}):
                # no login stored
                self.assertEqual(account_login('claude-code', now), {'state': 'missing', 'expires': None})
                self.assertEqual(account_login('codex', now), {'state': 'missing', 'expires': None})
                # present, with the end the file records (milliseconds there, seconds here)
                stored({'accessToken': ACCESS, 'refreshToken': REFRESH, 'expiresAt': (now + 3600) * 1000,
                        'refreshTokenExpiresAt': (now + month) * 1000, 'subscriptionType': 'max'})
                self.assertEqual(account_login('claude-code', now), {'state': 'present', 'expires': now + month})
                # near its end it is still present: the page warns from the date
                self.assertEqual(account_login('claude-code', now + month - 86400), {'state': 'present', 'expires': now + month})
                # past its end
                self.assertEqual(account_login('claude-code', now + month), {'state': 'ended', 'expires': now + month})
                # cleared by a refresh that failed: empty tokens and a mark, the date kept (observed 2026-11-18)
                stored({'accessToken': '', 'refreshToken': '', 'expiresAt': 0, 'refreshTokenExpiresAt': (now - 86400) * 1000, 'loginEnded': 'time_limit'})
                self.assertEqual(account_login('claude-code', now), {'state': 'ended', 'expires': now - 86400})
                stored({'accessToken': ACCESS, 'refreshToken': '', 'refreshTokenExpiresAt': (now + month) * 1000})
                self.assertEqual(account_login('claude-code', now)['state'], 'ended', 'a login without its refresh token cannot go on')
                stored({'accessToken': ACCESS, 'refreshToken': REFRESH})
                self.assertEqual(account_login('claude-code', now), {'state': 'present', 'expires': None}, 'no date recorded')
                stored({'accessToken': ACCESS, 'refreshToken': REFRESH, 'refreshTokenExpiresAt': True})
                self.assertEqual(account_login('claude-code', now), {'state': 'present', 'expires': None}, 'a date that is no number is no date')
                # a file with no login in it, and files that cannot be read or parsed
                (claude / '.credentials.json').write_text('{}')
                self.assertEqual(account_login('claude-code', now), {'state': 'missing', 'expires': None})
                for broken in ('not json', '[1]'):
                    (claude / '.credentials.json').write_text(broken)
                    self.assertEqual(account_login('claude-code', now), {'state': 'unreadable', 'expires': None})
                (claude / '.credentials.json').unlink(); (claude / '.credentials.json').mkdir()  # reading it raises an OSError, as a file of another owner does
                self.assertEqual(account_login('claude-code', now), {'state': 'unreadable', 'expires': None})
                (claude / '.credentials.json').rmdir()
                # Codex records no end: presence only
                (codex / 'auth.json').write_text(json.dumps({'auth_mode': 'chatgpt', 'OPENAI_API_KEY': None,
                    'tokens': {'id_token': CODEX, 'access_token': CODEX, 'refresh_token': CODEX, 'account_id': 'a'}, 'last_refresh': '2026-11-01T00:00:00Z'}))
                self.assertEqual(account_login('codex', now), {'state': 'present', 'expires': None})
                (codex / 'auth.json').write_text(json.dumps({'tokens': {'refresh_token': ''}}))
                self.assertEqual(account_login('codex', now), {'state': 'missing', 'expires': None})
                # what leaves the helper: the inventory document holds no token value
                stored({'accessToken': ACCESS, 'refreshToken': REFRESH, 'refreshTokenExpiresAt': (now + month) * 1000})
                (codex / 'auth.json').write_text(json.dumps({'tokens': {'access_token': CODEX, 'refresh_token': CODEX}}))
                empty = SimpleNamespace(list=lambda cipher=None: [], list_summaries=lambda: [])
                with patch('canvas_discovery.stores', return_value=(object(), empty, empty)), \
                     patch('canvas_discovery.generated_origins', return_value={}), patch('canvas_discovery.selections', return_value={}), \
                     patch('canvas_discovery.shutil.which', side_effect=lambda binary: '/usr/bin/' + binary), \
                     patch('canvas_discovery.time.time', return_value=now):
                    document = inventory()
        logins = {row['id']: row['login'] for row in document['providers']}
        self.assertEqual(logins, {'acp:claude-code': {'state': 'present', 'expires': now + month}, 'acp:codex': {'state': 'present', 'expires': None}})
        printed = json.dumps(document)
        for secret in (ACCESS, REFRESH, CODEX, 'SENTINEL'):
            self.assertNotIn(secret, printed)

    @unittest.skipIf(os.name == 'nt', 'the stand-in ACP binary is a POSIX shell script')
    def test_acp_discovery_child_never_receives_the_cipher_key(self):
        import asyncio
        with tempfile.TemporaryDirectory() as temp:
            out, binary = Path(temp) / 'seen', Path(temp) / 'fake-acp'
            binary.write_text('#!/bin/sh\n'
                              'if [ -n "${OH_SECRET_KEY+x}" ]; then echo inherited; else echo absent; fi > "$FAKE_ACP_OUT"\n'
                              'echo "$KEEP_ME" >> "$FAKE_ACP_OUT"\n'
                              'read -r request\n')  # take the initialize request before exiting: otherwise the
            # write can meet an already closed pipe and fail with ConnectionResetError instead
            binary.chmod(0o755)
            with patch.dict(os.environ, {'OH_SECRET_KEY': 'test-only-value', 'FAKE_ACP_OUT': str(out), 'KEEP_ME': 'kept'}):
                with self.assertRaises(ValueError):  # the stand-in answers nothing, so discovery fails
                    asyncio.run(asyncio.wait_for(acp_models(str(binary)), 10))
                self.assertEqual(os.environ['OH_SECRET_KEY'], 'test-only-value', 'only the child loses the key')
            self.assertEqual(out.read_text().split(), ['absent', 'kept'], 'the key is withheld, the rest is passed on')

    @unittest.skipIf(os.name == 'nt', 'the fake /proc uses a symlinked cwd')
    def test_main_puts_the_server_key_in_place_before_dispatch_and_fails_closed(self):
        from canvas_discovery import main
        def fake_proc(root, entries):
            for pid, (executable, environ) in entries.items():
                entry = Path(root) / str(pid); entry.mkdir()
                (entry / 'cmdline').write_bytes(executable + b'\0--port\x008000\0')
                (entry / 'environ').write_bytes(b'\0'.join(environ) + b'\0')
                (entry / 'cwd').symlink_to(root)
        seen = []
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp) / 'proc'; proc.mkdir()
            fake_proc(proc, {
                101: (b'/usr/bin/openhands-agent-server', [b'OH_SECRET_KEY=server-key', b'PATH=/usr/bin']),
                202: (b'/usr/bin/python3', [b'OH_SECRET_KEY=decoy-key']),  # not the agent server: ignored
            })
            with patch.dict(os.environ, {}, clear=False), \
                 patch('canvas_discovery.inventory', side_effect=lambda: seen.append(os.environ.get('OH_SECRET_KEY')) or {'ok': 1}):
                os.environ.pop('OH_SECRET_KEY', None)
                self.assertEqual(main({'action': 'inventory'}, proc_root=str(proc)), {'ok': 1})
            self.assertEqual(seen, ['server-key'], 'the server\'s key is in place when the action runs')
            empty = Path(temp) / 'empty'; empty.mkdir()
            with patch.dict(os.environ, {}, clear=False), patch('canvas_discovery.inventory') as action:
                os.environ.pop('OH_SECRET_KEY', None)
                with self.assertRaisesRegex(ValueError, 'unique Canvas server'):
                    main({'action': 'inventory'}, proc_root=str(empty))
                action.assert_not_called()
                self.assertNotIn('OH_SECRET_KEY', os.environ, 'nothing is put in place')
            with patch.dict(os.environ, {}, clear=False):
                with self.assertRaisesRegex(ValueError, 'Unknown action'):
                    main({'action': 'unknown'}, proc_root=str(proc))

    def test_a_full_profile_store_is_refused_before_anything_is_saved_with_counts_only(self):
        from canvas_discovery import check_profile_room, ProfileLimit, PROFILE_LIMIT
        class Store:
            def __init__(self, names): self.names = names
            def list(self): return [name + '.json' for name in self.names]
        mine = [f'review-m-{n}' for n in range(30)] + [f'auto-review-m-{n}' for n in range(5)]
        full = Store(mine + [f'private-{n}' for n in range(PROFILE_LIMIT - len(mine))])
        room = Store(['private-0'] * (PROFILE_LIMIT - 1))
        check_profile_room(room, room, needs_llm=True)
        check_profile_room(room, full, needs_llm=False)  # an ACP selection writes no LLM profile
        for agents, llms, label in [(full, room, 'agent'), (room, full, 'LLM')]:
            with self.subTest(label=label), self.assertRaises(ProfileLimit) as caught:
                check_profile_room(agents, llms, needs_llm=True)
            text = str(caught.exception)
            self.assertIn(f'Canvas holds {PROFILE_LIMIT} {label} profiles', text)
            self.assertIn('35 of them were generated by Auto Reviews', text)
            self.assertNotIn('private-', text, 'no profile name leaves the helper')
        self.assertEqual(PROFILE_LIMIT, 50)

    def test_prepare_reuses_a_match_in_a_full_store_and_saves_nothing_new_there(self):
        import sys, types
        import canvas_discovery
        from canvas_discovery import ProfileLimit, PROFILE_LIMIT
        saved = []
        class Store:
            def __init__(self, count): self.names = [f'review-m-{n}' for n in range(count)]
            def list(self): return [name + '.json' for name in self.names]
            def save(self, *args, **kwargs): saved.append(args[0])
            def load(self, name, **kwargs): raise FileNotFoundError(name)
            def lock(self): return threading.Lock()
        sdk = {name: types.ModuleType(name) for name in ['openhands', 'openhands.sdk', 'openhands.sdk.profiles', 'openhands.sdk.llm']}
        sdk['openhands.sdk.profiles'].validate_agent_profile = lambda payload: payload
        sdk['openhands.sdk.profiles'].save_profile_preserving_identity = lambda store, profile, **kw: saved.append(profile['name'])
        sdk['openhands.sdk.profiles'].OpenHandsAgentProfile = types.SimpleNamespace(model_fields={'enable_switch_llm_tool': None})
        sdk['openhands.sdk.llm'].LLM = lambda **kw: types.SimpleNamespace(**kw)
        connection = types.SimpleNamespace(get=lambda source, cipher=None: types.SimpleNamespace(base_url=None))
        known = {'review-codex-high': {'provider': 'acp:codex', 'model': 'codex', 'effort': 'high', 'switch': False}}
        for provider, model, full in [('connection:x', 'm', 'agent'), ('connection:x', 'm', 'LLM'), ('acp:codex', 'other', 'agent')]:
            agents, llms = Store(PROFILE_LIMIT if full == 'agent' else 1), Store(PROFILE_LIMIT if full == 'LLM' else 1)
            with self.subTest(provider=provider, full=full), patch.dict(sys.modules, sdk), \
                 patch('canvas_discovery.discover', return_value={'models': [{'id': model}]}), \
                 patch('canvas_discovery.normalize_effort', return_value=None), \
                 patch('canvas_discovery.selections', return_value=known), \
                 patch('canvas_discovery.stores', return_value=('cipher', connection, llms)), \
                 patch('canvas_discovery.agent_store', return_value=agents):
                with self.assertRaisesRegex(ProfileLimit, f'{PROFILE_LIMIT} {full} profiles'):
                    canvas_discovery.prepare({'provider': provider, 'model': model})
                self.assertEqual(saved, [], 'neither profile is saved, so no LLM profile is left behind')
        with patch.dict(sys.modules, sdk), \
             patch('canvas_discovery.discover', return_value={'models': [{'id': 'codex'}]}), \
             patch('canvas_discovery.normalize_effort', return_value='high'), \
             patch('canvas_discovery.selections', return_value=known), \
             patch('canvas_discovery.stores', return_value=('cipher', connection, Store(PROFILE_LIMIT))), \
             patch('canvas_discovery.agent_store', return_value=Store(PROFILE_LIMIT)):
            self.assertEqual(canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'codex', 'effort': 'high'}),
                             {'profile': 'review-codex-high'}, 'a full store still reuses a matching profile')
        with patch.dict(sys.modules, sdk), \
             patch('canvas_discovery.discover', return_value={'models': [{'id': 'm'}]}), \
             patch('canvas_discovery.normalize_effort', return_value=None), \
             patch('canvas_discovery.selections', return_value={}), \
             patch('canvas_discovery.stores', return_value=('cipher', connection, Store(PROFILE_LIMIT - 1))), \
             patch('canvas_discovery.agent_store', return_value=Store(PROFILE_LIMIT - 1)):
            name = canvas_discovery.prepare({'provider': 'connection:x', 'model': 'm'})['profile']
            self.assertEqual(saved, [name, name], 'with room left, both profiles are saved')
            saved.clear()
            with patch('canvas_discovery.stores', return_value=('cipher', connection, Store(PROFILE_LIMIT))), \
                 patch('canvas_discovery.discover', return_value={'models': [{'id': 'other'}]}):
                name = canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'other'})['profile']
            self.assertEqual(saved, [name], 'an account agent needs no LLM profile, so a full LLM store does not block it')

    def test_a_new_account_profile_does_not_inherit_the_copied_profiles_own_effort(self):
        import sys, types
        import canvas_discovery
        written = []
        class Agents:
            def list(self): return ['mine.json']
            def load(self, name, **kwargs):
                if name != 'mine': raise FileNotFoundError(name)
                return types.SimpleNamespace(model_dump=lambda mode=None: {'agent_kind': 'acp', 'acp_server': 'codex', 'id': 'i', 'revision': 3,
                                                                         'name': 'mine', 'acp_model': 'astra', 'acp_effort': 'high', 'acp_prompt_timeout': 1800.0})
            def lock(self): return threading.Lock()
        sdk = {name: types.ModuleType(name) for name in ['openhands', 'openhands.sdk', 'openhands.sdk.profiles', 'openhands.sdk.llm']}
        sdk['openhands.sdk.profiles'].validate_agent_profile = lambda payload: payload
        sdk['openhands.sdk.profiles'].save_profile_preserving_identity = lambda store, profile, **kw: written.append(dict(profile))
        sdk['openhands.sdk.llm'].LLM = lambda **kw: types.SimpleNamespace(**kw)
        known = {'mine': {'provider': 'acp:codex', 'model': 'astra', 'effort': 'high', 'switch': False}}
        empty = types.SimpleNamespace(list=lambda: [])
        with patch.dict(sys.modules, sdk), patch('canvas_discovery.discover', return_value={'models': [{'id': 'astra', 'efforts': ['low', 'high']}]}), \
             patch('canvas_discovery.selections', return_value=known), patch('canvas_discovery.stores', return_value=('cipher', None, empty)), \
             patch('canvas_discovery.agent_store', return_value=Agents()):
            self.assertEqual(canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'astra', 'effort': 'high'}), {'profile': 'mine'}, 'the same choice reuses it')
            low = canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'astra', 'effort': 'low'})['profile']
            default = canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'astra'})['profile']
        self.assertEqual([(p['name'], p['acp_model'], p['acp_effort']) for p in written], [(low, 'astra/low', None), (default, 'astra', None)])
        self.assertEqual(written[0]['acp_prompt_timeout'], 1800.0, 'the rest of the copied profile is kept')
        self.assertNotIn('id', written[0]); self.assertNotIn('revision', written[0])
        # an effort the chosen model does not list is refused before anything is saved; a model with no list takes any
        written.clear()
        listed = {'models': [{'id': 'narrow', 'efforts': ['low', 'max']}, {'id': 'open'}]}
        with patch.dict(sys.modules, sdk), patch('canvas_discovery.discover', return_value=listed),              patch('canvas_discovery.selections', return_value={}), patch('canvas_discovery.stores', return_value=('cipher', None, empty)),              patch('canvas_discovery.agent_store', return_value=Agents()):
            with self.assertRaisesRegex(ValueError, 'Reasoning effort is not available for this model'):
                canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'narrow', 'effort': 'ultra'})
            self.assertEqual(written, [])
            self.assertEqual(canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'narrow', 'effort': 'max'}), {'profile': 'review-narrow-max'})
            self.assertEqual(canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'narrow'}), {'profile': 'review-narrow'})
            self.assertEqual(canvas_discovery.prepare({'provider': 'acp:codex', 'model': 'open', 'effort': 'ultra'}), {'profile': 'review-open-ultra'})
        self.assertEqual([p['acp_model'] for p in written], ['narrow/max', 'narrow', 'open/ultra'])
        # every role of one save is checked before the first profile is written, against one model list per provider
        written.clear()
        events = []
        sdk['openhands.sdk.profiles'].save_profile_preserving_identity = lambda store, profile, **kw: (written.append(dict(profile)), events.append('write'))
        def listed_once(provider):  # a provider whose list loses `ultra` after its first answer
            events.append('discover')
            return {'models': [{'id': 'narrow', 'efforts': ['low', 'max'] if events.count('discover') > 1 else ['low', 'max', 'ultra']}]}
        good, top = {'provider': 'acp:codex', 'model': 'narrow', 'effort': 'max'}, {'provider': 'acp:codex', 'model': 'narrow', 'effort': 'ultra'}
        stale = {'provider': 'acp:codex', 'model': 'narrow', 'effort': 'xhigh'}
        with patch.dict(sys.modules, sdk), patch('canvas_discovery.discover', side_effect=listed_once), \
             patch('canvas_discovery.selections', return_value={}), patch('canvas_discovery.stores', return_value=('cipher', None, empty)), \
             patch('canvas_discovery.agent_store', return_value=Agents()), patch('canvas_discovery.server_environment', return_value={}):
            with self.assertRaisesRegex(ValueError, 'Reasoning effort is not available for this model') as refused:
                canvas_discovery.prepare_all([{'selection': good, 'switch': False}, {'selection': stale, 'switch': False}])
            self.assertEqual((written, events), ([], ['discover']), 'a refused later role: nothing is written, and the provider is asked once')
            self.assertEqual((type(refused.exception), refused.exception.reason, refused.exception.index), (canvas_discovery.Refused, 'effort', 1))
            # the helper's answer names the reason and the role's place, and nothing else
            gone = dict(good, model='gone')
            for request, document in [
                    ({'action': 'prepare_all', 'selections': [{'selection': good}, {'selection': stale}]}, {'error': 'refused', 'reason': 'effort', 'index': 1}),
                    ({'action': 'prepare_all', 'selections': [{'selection': gone}, {'selection': good}]}, {'error': 'refused', 'reason': 'model', 'index': 0}),
                    ({'action': 'prepare_all', 'selections': [{'selection': dict(good, effort='turbo')}]}, {'error': 'refused', 'reason': 'effort', 'index': 0}),
                    ({'action': 'prepare', 'selection': gone}, {'error': 'refused', 'reason': 'model', 'index': None})]:
                with self.subTest(request=request):
                    self.assertEqual(canvas_discovery.answer(request), (document, 0))
            # the shape of a selection is one definition, shared with the settings service
            self.assertEqual(canvas_discovery.selection_parts(good), ('acp:codex', 'narrow'))
            for odd in (None, [], {}, {'provider': 'acp:codex'}, {'model': 'narrow'}, dict(good, model=''), dict(good, model=7), dict(good, provider='codex'),
                        dict(good, provider=None), dict(good, extra='x'), dict(good, provider=':codex'), dict(good, provider='acp:'), dict(good, provider=':'),
                        dict(good, effort=['max']), dict(good, effort=5)):
                with self.subTest(odd=odd), self.assertRaises(ValueError) as shape:
                    canvas_discovery.selection_parts(odd)
                self.assertNotIsInstance(shape.exception, canvas_discovery.Refused)
            self.assertEqual(canvas_discovery.answer({'action': 'prepare_all', 'selections': [{'selection': dict(good, model='')}]})[1], 1)
            # a request that is no selection at all stays a plain failure, and so does an effort that is no text
            self.assertEqual(canvas_discovery.answer({'action': 'prepare_all', 'selections': [{'selection': {'provider': 'acp:codex'}}]})[1], 1)
            self.assertEqual(canvas_discovery.answer({'action': 'prepare_all', 'selections': [{'selection': dict(good, effort=['max'])}]})[1], 1)
            self.assertEqual((written, events.count('write')), ([], 0))
            events.clear()
            with self.assertRaisesRegex(ValueError, 'Reasoning profiles need an API provider'):
                canvas_discovery.prepare_all([{'selection': good, 'switch': True}])
            for odd in (None, {}, [None], ['x'], [{}], [{'selection': None}]):
                with self.subTest(odd=odd), self.assertRaises((ValueError, TypeError)): canvas_discovery.prepare_all(odd)
            self.assertEqual(written, [])
            events.clear()
            answer = canvas_discovery.main({'action': 'prepare_all', 'selections': [{'selection': good}, {'selection': top}]})
        self.assertEqual(answer, {'profiles': ['review-narrow-max', 'review-narrow-ultra']})
        self.assertEqual(events, ['discover', 'write', 'write'], 'no model list is fetched after the first write: a list that changes meanwhile refuses nothing')
        self.assertEqual([p['acp_model'] for p in written], ['narrow/max', 'narrow/ultra'])

    def test_the_switch_tool_is_the_flag_of_sdk_1_49_or_an_entry_of_tools_from_sdk_1_51(self):
        import sys, types
        import canvas_discovery
        from canvas_discovery import has_switch, switch_fields
        Tool = lambda name: types.SimpleNamespace(name=name, model_dump=lambda mode=None: {'name': name, 'params': {}})
        Flag = type('Flag', (), {'model_fields': {'enable_switch_llm_tool': None, 'tools': None}})
        Tools = type('Tools', (), {'model_fields': {'tools': None}})
        def agent(cls, **fields):
            made = cls(); made.__dict__.update(fields); return made
        self.assertTrue(has_switch(agent(Flag, enable_switch_llm_tool=True, tools=None)))
        self.assertFalse(has_switch(agent(Flag, enable_switch_llm_tool=False, tools=[Tool('switch_llm')])))  # 1.49: the flag decides
        self.assertTrue(has_switch(agent(Tools, tools=None)))  # the standard set includes it
        self.assertTrue(has_switch(agent(Tools, tools=[Tool('terminal'), Tool('switch_llm')])))
        self.assertFalse(has_switch(agent(Tools, tools=[Tool('terminal')])))
        self.assertFalse(has_switch(agent(Tools, tools=[])))
        standard = [Tool(n) for n in ['terminal', 'file_editor', 'task_tracker', 'browser_tool_set', 'switch_llm']]
        for fields, expected in [({'enable_switch_llm_tool': None}, [{'enable_switch_llm_tool': True}, {'enable_switch_llm_tool': False}]),
                                 ({'tools': None}, [{'tools': [t.model_dump() for t in standard]}, {'tools': [t.model_dump() for t in standard[:-1]]}])]:
            sdk = {name: types.ModuleType(name) for name in ['openhands', 'openhands.sdk', 'openhands.sdk.profiles', 'openhands.sdk.tool', 'openhands.sdk.tool.defaults']}
            sdk['openhands.sdk.profiles'].OpenHandsAgentProfile = types.SimpleNamespace(model_fields=fields)
            sdk['openhands.sdk.tool.defaults'].resolve_tool_specs = lambda tools, enable_browser: standard if tools is None and enable_browser else None
            with self.subTest(fields=fields), patch.dict(sys.modules, sdk):
                self.assertEqual([switch_fields(True), switch_fields(False)], expected)

    def test_the_helper_answers_a_full_store_distinctly_and_anything_else_with_fixed_text(self):
        from canvas_discovery import answer, ProfileLimit
        with patch('canvas_discovery.main', return_value={'profile': 'p'}):
            self.assertEqual(answer({'action': 'prepare'}), ({'profile': 'p'}, 0))
        with patch('canvas_discovery.main', side_effect=ProfileLimit('Canvas holds 50 agent profiles')):
            self.assertEqual(answer({'action': 'prepare'}), ({'error': 'profile-limit', 'message': 'Canvas holds 50 agent profiles'}, 0))
        for failure in [ValueError('sk-secret'), OSError('sk-secret'), KeyError('sk-secret')]:
            with self.subTest(failure=type(failure).__name__), patch('canvas_discovery.main', side_effect=failure):
                document, status = answer({'action': 'prepare'})
                self.assertEqual(status, 1)
                self.assertEqual(document, {'error': 'Discovery failed. Check provider credentials, URL, and account login in Canvas.'})

    def test_effort_helpers(self):
        self.assertEqual(split_codex_model('gpt-6-astra/xhigh'), ('gpt-6-astra', 'xhigh'))
        self.assertEqual(split_codex_model('gpt-6-astra'), ('gpt-6-astra', None))
        self.assertEqual(split_codex_model('vendor/model'), ('vendor/model', None))  # unknown suffix is part of the id
        self.assertEqual(split_codex_model('gpt-6.2-astra/ultra'), ('gpt-6.2-astra', 'ultra'))
        self.assertEqual(split_codex_model('gpt-6.2-astra/max'), ('gpt-6.2-astra', 'max'))
        self.assertEqual(effort_options('acp:codex'), ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'])
        self.assertEqual(effort_options('acp:claude-code'), [])
        self.assertIn('max', effort_options('connection:x'))
        self.assertEqual(normalize_effort('connection:x', None), 'high')
        self.assertEqual(normalize_effort('acp:codex', None), None)
        self.assertEqual(normalize_effort('acp:codex', 'xhigh'), 'xhigh')
        self.assertEqual(normalize_effort('acp:codex', 'max'), 'max')
        self.assertEqual(normalize_effort('acp:codex', 'ultra'), 'ultra')
        for provider, effort in [('acp:codex', 'none'), ('acp:codex', 'turbo'), ('acp:claude-code', 'high'), ('connection:x', 'ultra'), ('connection:x', 'turbo'), ('connection:x', 5)]:
            with self.subTest(provider=provider, effort=effort), self.assertRaises(ValueError): normalize_effort(provider, effort)
        text = block('fast', 'deep')
        self.assertIn('starts on LLM profile `fast`', text); self.assertIn('profile_name\n`deep`', text)
        for reading, deep in [('same', 'same'), ('', 'deep'), ('fast', None)]:
            with self.assertRaises(ValueError): block(reading, deep)
        # Drift guard: the site that renders this contract statically must carry the same prose.
        site = json.loads((Path(__file__).resolve().parent.parent / 'sites' / 'site-b-gitea.json').read_text(encoding='utf-8'))
        self.assertEqual(block('astra-high', 'astra').strip(), site['REASONING_PROFILES'].strip())

    def test_model_strings_use_the_proxy_prefix_for_custom_endpoints(self):
        self.assertEqual(model_string('gpt-6-astra', proxied=True), 'litellm_proxy/gpt-6-astra')
        self.assertEqual(model_string('gpt-6-astra', proxied=False), 'openai/gpt-6-astra')
        for saved in ('litellm_proxy/gpt-6-astra', 'openai/gpt-6-astra', 'gpt-6-astra'):
            self.assertEqual(bare_model(saved), 'gpt-6-astra')
        self.assertEqual(bare_model('vendor/model'), 'vendor/model')  # unknown prefixes are part of the id
        self.assertEqual(model_string('claude-a', proxied=False, dialect='anthropic'), 'anthropic/claude-a')
        self.assertEqual(model_string('claude-a', proxied=True, dialect='anthropic'), 'anthropic/claude-a')
        self.assertEqual((bare_model('anthropic/claude-a', 'anthropic'), bare_model('anthropic/claude-a')), ('claude-a', 'anthropic/claude-a'))
        self.assertEqual(effort_body('high', proxied=True), {'reasoning_effort': 'high'})
        self.assertEqual((effort_body('high', proxied=False), effort_body(None, proxied=True)), ({}, {}))

    def test_profile_names_are_readable_unique_and_legal(self):
        self.assertEqual(profile_name('gpt-5-6-sol', 'max', False, set()), 'review-gpt-5-6-sol-max')
        self.assertEqual(profile_name('gpt-5-6-sol', 'low', True, set()), 'review-gpt-5-6-sol-low-reading')
        self.assertEqual(profile_name('opus[1m]', None, False, set()), 'review-opus-1m')
        self.assertEqual([_stem(e) for e in ('CC-gpt-5.6-sol', 'CC-gpt-5.6-sol.json', 'a.json.json')], ['CC-gpt-5.6-sol', 'CC-gpt-5.6-sol', 'a.json'])
        self.assertEqual(profile_name('gpt-6-astra', 'xhigh', False, {'review-gpt-6-astra-xhigh', 'review-gpt-6-astra-xhigh-2'}), 'review-gpt-6-astra-xhigh-3')
        legal = __import__('re').compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
        for model in ('a' * 80, '../../etc', '[[]]', 'GPT-4.1 mini', 'x/y'):
            with self.subTest(model=model):
                name = profile_name(model, 'xhigh', True, {f'review-{model}-xhigh-reading'})
                self.assertTrue(legal.fullmatch(name), name); self.assertLessEqual(len(name), 64)

    def test_invalid_provider_urls(self):
        for url in ['file:///etc/passwd', 'https://user:pass@example.com', 'https://example.com?key=x']:
            with self.assertRaises(ValueError): api_models(url, 'test-secret')

    def test_control_passes_only_metadata_and_suppresses_subprocess_errors(self):
        import review_control
        with patch('review_control.subprocess.run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '{"models": []}'
            self.assertEqual(review_control.discovery('models', provider='acp:codex'), {'models': []})
            self.assertEqual(json.loads(run.call_args.kwargs['input']), {'action': 'models', 'provider': 'acp:codex'})
            run.return_value.returncode = 1
            run.return_value.stdout = 'secret data'
            with self.assertRaisesRegex(OSError, '^Canvas discovery failed$'):
                review_control.discovery('inventory')


if __name__ == '__main__': unittest.main()
