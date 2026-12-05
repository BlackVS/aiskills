"""Run inside the existing Canvas environment; emit only public model metadata."""
import asyncio
import json
import re
import os
import shutil
import signal
import time
import urllib.request
import urllib.error
from urllib.parse import quote, urlsplit
from pathlib import Path


def server_environment(proc_root='/proc'):
    """Match the running server's cipher and storage without persisting secrets."""
    configs = []
    for command in Path(proc_root).glob('[0-9]*/cmdline'):
        try:
            executable = command.read_bytes().split(b'\0')[0].split(b'/')[-1]
            if executable != b'openhands-agent-server':
                continue
            raw = dict(part.split(b'=', 1) for part in
                (command.parent / 'environ').read_bytes().split(b'\0') if b'=' in part)
            key = raw.get(b'OH_SECRET_KEY')
            if not key:
                continue
            cwd = (command.parent / 'cwd').resolve(strict=True)
            # The SDK builds its configuration from OH_* variables only (no config file since
            # agent-server 1.27 / SDK 1.49): the cipher key, and the store root when it is set.
            config = {'OH_SECRET_KEY': key.decode()}
            persistence = raw.get(b'OH_PERSISTENCE_DIR')
            if persistence is not None:  # otherwise the SDK default applies
                path = Path(persistence.decode())
                config['OH_PERSISTENCE_DIR'] = str(path if path.is_absolute() else cwd / path)
            configs.append(config)
        except (OSError, ValueError, UnicodeError):
            continue
    if not configs or any(config != configs[0] for config in configs[1:]):
        raise ValueError('Cannot identify a unique Canvas server configuration')
    return configs[0]

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


# Reasoning effort per provider kind. API providers carry it on the LLM profile
# (SDK: reasoning_effort, provider strings pass through). Codex account agents
# carry it in the ACP model id ("model/effort", which the SDK splits into the
# reasoning_effort config option); the Claude account adapter takes none.
API_EFFORTS = ['none', 'low', 'medium', 'high', 'xhigh', 'max']
CODEX_EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max', 'ultra']  # every effort the adapter names; a model may take fewer
API_DEFAULT_EFFORT = 'high'  # the SDK default when a profile sets none


def effort_options(provider):
    kind, name = provider.split(':', 1)
    if kind != 'acp':
        return API_EFFORTS
    return CODEX_EFFORTS if name == 'codex' else []


def split_codex_model(acp_model):
    """'gpt-6-astra/xhigh' -> ('gpt-6-astra', 'xhigh'); no suffix -> (model, None)."""
    base, sep, effort = (acp_model or '').rpartition('/')
    if sep and base and effort in CODEX_EFFORTS:
        return base, effort
    return acp_model, None


class Refused(ValueError):
    """A selection its provider does not offer now. `reason` is one of a few fixed words
    (`model`, `effort`), never text from a provider, so it may leave the helper and tell the
    person what to choose again; `index` is the selection's place in a request of several."""
    def __init__(self, reason, text, index=None):
        super().__init__(text)
        self.reason, self.index = reason, index


def normalize_effort(provider, effort):
    """Validate an effort for a provider kind and apply the API default."""
    options = effort_options(provider)
    if effort is not None and not isinstance(effort, str):
        raise ValueError('Invalid reasoning effort')  # no choice a person made: a malformed request
    if effort is not None and effort not in options:
        raise Refused('effort', 'Reasoning effort is not available for this provider')
    if effort is None and provider.split(':', 1)[0] != 'acp':
        return API_DEFAULT_EFFORT
    return effort


ANTHROPIC_VERSION = '2023-06-01'  # the API version Anthropic requires on every request
ANTHROPIC_MAX_PAGES = 10  # of up to 1000 models each; a list that never ends is refused
# Seconds after which no further page of a list is started. A page in flight is not cut: a slow one
# may end later, and review-control's 55 s for the whole helper is the hard limit.
API_MODELS_BUDGET = 30


def _now():
    return time.monotonic()  # its own name, so a test can move this clock and no other


def _model_page(url, headers, deadline):
    """One GET of a model list, never past a redirect. It is not started once `deadline` has passed,
    and each wait on the socket is bounded by what was left then (15 s at most); the read as a whole
    is not, so the caller's own timeout stays the hard limit."""
    remaining = min(15, deadline - _now())
    if remaining <= 0:
        raise TimeoutError('Model list took too long')
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.build_opener(NoRedirect).open(request, timeout=remaining) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('Model response too large')
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('data'), list):
        raise ValueError('Provider did not return a model list')
    return data


def connection_dialect(connection):
    """How a Canvas provider connection is spoken to: `anthropic` for Anthropic's own API, else
    `openai`, the OpenAI-compatible shape every other connection kind uses."""
    return 'anthropic' if getattr(connection, 'provider', None) == 'anthropic' else 'openai'


def api_models(base_url, key, dialect='openai'):
    """Query the configured provider only; never forward its key on redirects.

    `openai`: GET <base>/models with a bearer token (the base URL carries its own version
    path, `.../v1`). `anthropic`: GET <base>/v1/models with `x-api-key` and
    `anthropic-version` (the base URL is the host, as Canvas stores it and litellm expects;
    one that already ends in `/v1` gets no second one)."""
    parsed = urlsplit(base_url or '')
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Invalid provider URL')
    base = base_url.rstrip('/')
    deadline = _now() + API_MODELS_BUDGET
    if dialect == 'anthropic':
        # Anthropic pages the list: follow `has_more` with `after_id=<last_id>`, on the same
        # endpoint with the same headers, for a bounded number of pages, none started past the deadline
        url = base + ('/models' if base.endswith('/v1') else '/v1/models') + '?limit=1000'
        headers = {'x-api-key': key, 'anthropic-version': ANTHROPIC_VERSION, 'Accept': 'application/json'}
        rows, after = [], None
        for _ in range(ANTHROPIC_MAX_PAGES):
            data = _model_page(url + ('&after_id=' + quote(after, safe='') if after else ''), headers, deadline)
            rows += data['data']
            if data.get('has_more') is not True:
                break
            last = data.get('last_id')
            if not isinstance(last, str) or not last or last == after:
                raise ValueError('Provider did not say where its model list continues')
            after = last
        else:
            raise ValueError('Model list has too many pages')
    else:
        rows = _model_page(base + '/models', {'Authorization': 'Bearer ' + key, 'Accept': 'application/json'},
                           deadline)['data']
    return [{'id': model, 'label': model} for model in sorted({
        row['id'] for row in rows if isinstance(row, dict)
        and isinstance(row.get('id'), str) and 0 < len(row['id']) <= 256})]


EFFORT_ENTRY = re.compile(r'(.+)\[([a-z]+)\]')  # `gpt-6-astra[xhigh]`: one model at one effort


def session_models(result):
    """The models a new ACP session advertises: {id, label}, and `efforts` for a model the
    adapter also lists at each of its efforts (`<model>[<effort>]` beside the model option)."""
    rows = []
    for option in result.get('configOptions', []):
        if option.get('id') == 'model' or option.get('category') == 'model':
            for item in option.get('options', []):
                rows.extend(item.get('options', [item]))
    if not rows:
        rows = result.get('models', {}).get('availableModels', [])
    found = {}
    for row in rows:
        model = row.get('value', row.get('modelId'))
        if isinstance(model, str) and model:
            found[model] = {'id': model, 'label': row.get('name', model)}
    if not found:
        raise ValueError('ACP did not advertise models')
    listed = result.get('models')
    listed = listed.get('availableModels') if isinstance(listed, dict) else None
    for row in listed if isinstance(listed, list) else []:
        name = row.get('modelId') if isinstance(row, dict) else None
        entry = EFFORT_ENTRY.fullmatch(name) if isinstance(name, str) else None
        if entry and entry[1] in found and entry[2] not in found[entry[1]].setdefault('efforts', []):
            found[entry[1]]['efforts'].append(entry[2])
    return list(found.values())


def child_environment():
    """This process's environment without the cipher key copied in from the agent server:
    an account agent started for model discovery has no use for it."""
    return {name: value for name, value in os.environ.items() if name != 'OH_SECRET_KEY'}


async def acp_models(binary):
    process = await asyncio.create_subprocess_exec(binary,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True, limit=2_000_000,
        env=child_environment())
    async def rpc(number, method, params):
        process.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': number,
            'method': method, 'params': params}) + '\n').encode())
        await process.stdin.drain()
        while True:
            line = await process.stdout.readline()
            if not line:
                raise ValueError('ACP exited before discovery completed')
            event = json.loads(line)
            if event.get('id') == number and 'method' not in event:
                if 'error' in event:
                    raise ValueError('ACP authentication or discovery failed')
                return event['result']
            if 'id' in event and 'method' in event:
                process.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': event['id'],
                    'error': {'code': -32601, 'message': 'Discovery does not execute tools'}}) + '\n').encode())
                await process.stdin.drain()
    try:
        async with asyncio.timeout(35):
            await rpc(1, 'initialize', {'protocolVersion': 1, 'clientCapabilities': {}})
            return session_models(await rpc(2, 'session/new', {'cwd': '/tmp', 'mcpServers': []}))
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.wait()


def stores():
    """(cipher, provider connections store, LLM profile store) of the running server.

    SDK 1.46 exposed process-wide accessors in the agent server's persistence
    package; SDK 1.49 dropped them and constructs the stores on the default
    persistence directory (`OH_PERSISTENCE_DIR`, else `~/.openhands`).
    SDK 1.66 dropped `get_default_config`; `load_config` in the same module
    builds the same configuration from the OH_* variables, cipher included.
    """
    try:
        from openhands.agent_server.config import get_default_config as server_config
    except ImportError:  # SDK >= 1.66
        from openhands.agent_server.config import load_config as server_config
    cipher = server_config().cipher
    try:
        from openhands.agent_server.persistence import get_provider_connections_store, get_llm_profile_store
        return cipher, get_provider_connections_store(), get_llm_profile_store()
    except ImportError:
        from openhands.sdk.llm.provider_connection_store import ProviderConnectionStore
        from openhands.sdk.llm.llm_profile_store import LLMProfileStore
        base = persistence_dir()
        connections = ProviderConnectionStore(base / 'provider-connections')
        return cipher, connections, LLMProfileStore(base / 'profiles', provider_store=connections)


def persistence_dir():
    """The server's persistence root (`OH_PERSISTENCE_DIR`, else `~/.openhands`).

    SDK 1.49 builds the two profile stores under it by default but not the
    provider-connection store, so every store is given its directory explicitly.
    """
    from openhands.sdk.utils.path import get_user_persistence_dir
    return Path(get_user_persistence_dir())


def agent_store():
    try:
        from openhands.agent_server.persistence import get_agent_profile_store
    except ImportError:  # SDK >= 1.49
        from openhands.sdk.profiles.agent_profile_store import AgentProfileStore
        return AgentProfileStore(persistence_dir() / 'agent-profiles')
    return get_agent_profile_store()


GENERATED_PREFIXES = ('review-', 'auto-review-')
PROFILE_LIMIT = 50  # passed to both stores as max_profiles


class ProfileLimit(Exception):
    """A profile store is full. The text holds counts only and is shown to the user."""


def check_profile_room(agents, llms, needs_llm):
    """Refuse before anything is saved when a store prepare() writes to is full, so a full
    agent store cannot leave a new LLM profile behind, and say how many profiles Auto Reviews
    generated there: nothing deletes them, and they are what a person can clean up."""
    for label, store, needed in (('agent', agents, True), ('LLM', llms, needs_llm)):
        names = [_stem(entry) for entry in store.list()] if needed else []
        if len(names) >= PROFILE_LIMIT:
            generated = sum(name.startswith(GENERATED_PREFIXES) for name in names)
            raise ProfileLimit(f'Canvas holds {len(names)} {label} profiles, its limit of {PROFILE_LIMIT}; '
                f'{generated} of them were generated by Auto Reviews (named review-...). Delete the ones '
                'no longer selected in Canvas, then save again.')


def is_generated(agent):
    """An agent profile the app created: OpenHands kind, its LLM profile shares its
    name, and the name carries the app's prefix (`review-`; `auto-review-` before
    1.14.0). Hand-made pairs that happen to share a name are not generated."""
    return (agent.agent_kind != 'acp' and agent.llm_profile_ref == agent.name
            and agent.name.startswith(GENERATED_PREFIXES))


def inline_sources():
    """Hand-made inline-key LLM profiles by name -> (base_url, key); unreadable ones skipped."""
    cipher, _, llms = stores()
    agents = agent_store()
    generated = {a.name for a in (agents.load(f) for f in agents.list()) if is_generated(a)}
    sources = {}
    for summary in sorted(llms.list_summaries(), key=lambda row: row['name']):
        name = summary['name']
        if name in generated or summary.get('provider_connection_id') or not summary.get('api_key_set'):
            continue
        try:
            llm = llms.load(name, cipher=cipher, resolve_provider=False)
        except (ValueError, FileNotFoundError):
            continue
        sources[name] = (llm.base_url, llm.api_key.get_secret_value() if llm.api_key else None)
    return sources


def canonical_source(name, sources=None):
    """The first (by name) hand-made inline profile with the same endpoint and key.

    Several hand-made profiles may share one endpoint and key; the app treats them
    as one source so a variant is attributed and reused the same way whichever of
    them was picked."""
    sources = inline_sources() if sources is None else sources
    identity = sources.get(name)
    if identity is None:
        return name
    return next(n for n, i in sources.items() if i == identity)


def generated_origins():
    """Map each LLM profile the app generated from an inline-key profile to its
    canonical source. A variant whose source is gone maps to nothing and is
    treated like a hand-made profile (listed, and its own provider)."""
    cipher, _, llms = stores()
    agents = agent_store()
    sources = inline_sources()
    by_identity = {}
    for name, identity in sources.items():
        by_identity.setdefault(identity, name)
    origins = {}
    for agent in (agents.load(f) for f in agents.list()):
        if not is_generated(agent):
            continue
        try:
            llm = llms.load(agent.name, cipher=cipher, resolve_provider=False)
        except (ValueError, FileNotFoundError):
            continue
        if llm.provider_connection_id:
            continue
        source = by_identity.get((llm.base_url, llm.api_key.get_secret_value() if llm.api_key else None))
        if source:
            origins[agent.name] = source
    return origins


def login_file(provider):
    """Where an account adapter keeps its login, in this server's environment."""
    if provider == 'claude-code':
        return Path(os.environ.get('CLAUDE_CONFIG_DIR') or os.path.expanduser('~/.claude')) / '.credentials.json'
    return Path(os.environ.get('CODEX_HOME') or os.path.expanduser('~/.codex')) / 'auth.json'


def account_login(provider, now=None):
    """The state of an account adapter's login, as {'state', 'expires'}: `present`, `ended`
    (cleared, or past its end), `missing` (no login stored) or `unreadable` (the file is
    there and this server cannot read or parse it). `expires` is when the login ends, in
    seconds since the epoch, or None where the file records no end (Codex records none).

    A login ends on its own: a Claude subscription login lasts about a month, and reviews on
    that account fail from then on. Only presence and dates are read. A token contributes one
    fact, whether it is there; its value is never copied, returned or logged."""
    try:
        data = json.loads(login_file(provider).read_text())
    except FileNotFoundError:
        return {'state': 'missing', 'expires': None}
    except (OSError, ValueError):
        return {'state': 'unreadable', 'expires': None}
    if not isinstance(data, dict):
        return {'state': 'unreadable', 'expires': None}
    expires = None
    if provider == 'claude-code':
        oauth = data.get('claudeAiOauth')
        if not isinstance(oauth, dict):
            return {'state': 'missing', 'expires': None}
        present = bool(oauth.get('accessToken')) and bool(oauth.get('refreshToken'))
        ends = oauth.get('refreshTokenExpiresAt')  # milliseconds
        if isinstance(ends, (int, float)) and not isinstance(ends, bool) and ends > 0:
            expires = ends / 1000
        ended = not present or bool(oauth.get('loginEnded')) or (expires is not None and expires <= (time.time() if now is None else now))
        return {'state': 'ended' if ended else 'present', 'expires': expires}
    tokens = data.get('tokens')
    present = isinstance(tokens, dict) and bool(tokens.get('refresh_token')) or bool(data.get('OPENAI_API_KEY'))
    return {'state': 'present' if present else 'missing', 'expires': None}


def inventory():
    """Provider rows for the app. The app treats `id` as opaque: a row it may edit says so with
    `editable` and carries the Canvas connection's own id in `connection_id`, so the id's
    namespace (`connection:`, `profile:`, `acp:`) is parsed only on this side."""
    cipher, connections, profiles = stores()
    generated = generated_origins()
    providers = [{'id': 'connection:' + c.id, 'name': c.display_name,
        'kind': 'api', 'url': c.base_url, 'editable': True, 'connection_id': c.id}
        for c in connections.list(cipher=cipher)]
    for summary in profiles.list_summaries():
        if not summary.get('provider_connection_id') and summary.get('api_key_set') and summary['name'] not in generated:
            providers.append({'id': 'profile:' + summary['name'], 'name': summary['name'],
                'kind': 'api', 'url': summary.get('base_url'), 'editable': False})
    for provider, binary, label in [('claude-code', 'claude-agent-acp', 'Claude'), ('codex', 'codex-acp', 'Codex')]:
        if shutil.which(binary):
            providers.append({'id': 'acp:' + provider, 'name': label,
                'kind': 'subscription', 'editable': False, 'login': account_login(provider)})
    for row in providers:
        row['efforts'] = effort_options(row['id'])
        row['switchable'] = row['kind'] == 'api'  # switch_llm exists only for LLM-profile agents
    return {'providers': providers, 'selections': selections()}


SWITCH_LLM_TOOL = 'switch_llm'


def has_switch(agent):
    """Whether an OpenHands-kind agent profile gives its conversations the switch_llm tool.

    SDK 1.49 has a per-profile flag (on by default). SDK 1.51 retired it: the tool is
    selected in `tools`, where None is the standard set, which includes it.
    """
    if 'enable_switch_llm_tool' in type(agent).model_fields:
        return bool(agent.enable_switch_llm_tool)
    return agent.tools is None or any(tool.name == SWITCH_LLM_TOOL for tool in agent.tools)


def switch_fields(switch):
    """The agent profile fields that turn the switch_llm tool on or off on the installed SDK.

    Without the flag both profiles of a generated pair pin the standard tool set, the
    reading profile's with switch_llm, so the pair differs in that tool only (as the SDK's
    own migration pins it for a stored profile with the flag off).
    """
    from openhands.sdk.profiles import OpenHandsAgentProfile
    if 'enable_switch_llm_tool' in OpenHandsAgentProfile.model_fields:
        return {'enable_switch_llm_tool': bool(switch)}
    from openhands.sdk.tool.defaults import resolve_tool_specs
    return {'tools': [tool.model_dump(mode='json') for tool in resolve_tool_specs(None, enable_browser=True)
                      if switch or tool.name != SWITCH_LLM_TOOL]}


# An npm package spec with a fixed version, as a launch command names it: `@scope/name@1.2.3`,
# also as npx's `--package=@scope/name@1.2.3`.
PINNED_PACKAGE = re.compile(r'(?:--package=)?((?:@[^/\s@]+/)?[^/\s@]+)@(\d[^\s]*)')


def pinned_adapter(command):
    """(package, version) when an ACP launch command names its adapter package at a fixed version,
    else None. Such a profile runs that version whatever adapter the site installs on PATH."""
    import shlex
    try:
        tokens = shlex.split(command or '')
    except ValueError:  # unbalanced quotes: nothing to read
        return None
    for token in tokens:
        match = PINNED_PACKAGE.fullmatch(token)
        if match:
            return match[1], match[2]
    return None


def pin_warning(command, binary):
    """The warning for an account profile whose own launch command pins its adapter (None when it
    does not). It is a warning, not a problem: the profile runs, but on its pinned adapter, which can
    reject a model the site's adapter lists, and Auto Reviews copies the command into new profiles."""
    pinned = pinned_adapter(command)
    if not pinned:
        return None
    fix = f'; set its command to `{binary}` in Canvas' if binary else ''
    return (f'its own launch command pins {pinned[0]} {pinned[1]}, so it ignores the adapter installed on PATH '
            f'and a newer model can fail when a review starts{fix}')


def selections():
    from openhands.sdk.settings.acp_providers import detect_acp_provider_by_command
    import shlex
    cipher, connections, llms = stores()
    agents = agent_store()
    origins = generated_origins()
    dialects = {c.id: connection_dialect(c) for c in connections.list(cipher=cipher)}
    result = {}
    for filename in agents.list():
        agent = agents.load(filename)
        warning = None
        if agent.agent_kind == 'acp':
            server = agent.acp_server
            if server == 'custom' and agent.acp_command:
                detected = detect_acp_provider_by_command(shlex.split(agent.acp_command))
                server = detected.key if detected else server
                warning = pin_warning(agent.acp_command, getattr(detected, 'binary_name', None))
            provider = 'acp:' + server
            model, effort = split_codex_model(agent.acp_model) if server == 'codex' else (agent.acp_model, None)
            if server == 'codex':  # a profile's own effort field wins over the id's suffix, as in the SDK
                own = getattr(agent, 'acp_effort', None)
                effort = own if isinstance(own, str) and own in CODEX_EFFORTS else effort
            switch = False
        else:
            try:
                llm = llms.load(agent.llm_profile_ref, cipher=cipher)
            except (ValueError, FileNotFoundError):
                # Shown to the person with what is missing; never dropped or repaired here.
                result[agent.name] = {'provider': 'profile:' + str(agent.llm_profile_ref), 'model': None, 'effort': None,
                                      'switch': has_switch(agent),
                                      'problem': f'LLM profile {agent.llm_profile_ref!r} not found'}
                continue
            provider = ('connection:' + llm.provider_connection_id if llm.provider_connection_id
                else 'profile:' + origins.get(agent.llm_profile_ref, agent.llm_profile_ref))
            model = bare_model(llm.model, dialects.get(llm.provider_connection_id, 'openai'))
            effort = getattr(llm, 'reasoning_effort', None) or API_DEFAULT_EFFORT
            switch = has_switch(agent)
        result[agent.name] = {'provider': provider, 'model': model, 'effort': effort, 'switch': switch}
        if warning:
            result[agent.name]['warning'] = warning
    return result


def kind_of(provider):
    return provider.split(':', 1)[0]


MODEL_PREFIXES = {'openai': ('litellm_proxy/', 'openai/'), 'anthropic': ('anthropic/',)}


def bare_model(model, dialect='openai'):
    """The advertised model id behind a saved LLM profile's model string."""
    for prefix in MODEL_PREFIXES[dialect]:
        if model.startswith(prefix):
            return model[len(prefix):]
    return model


def model_string(model, proxied, dialect='openai'):
    """Model string for a generated LLM profile.

    A custom endpoint (any base_url) is addressed as `litellm_proxy/<model>`:
    with `openai/`, litellm's chat-to-Responses bridge reroutes every step that
    carries tools and a reasoning effort for a model its cost map knows to
    `/responses`, which such proxies do not serve (every gpt-6-astra review died
    on a 404). `openai/` stays for OpenAI itself. An Anthropic connection is
    `anthropic/<model>`, litellm's own Anthropic provider, whatever its URL.
    """
    if dialect == 'anthropic':
        return 'anthropic/' + model
    return ('litellm_proxy/' if proxied else 'openai/') + model


def effort_body(effort, proxied):
    """litellm's proxy provider drops `reasoning_effort` (it does not know the model
    as a reasoning model and `drop_params` is on), and a proxied upstream refused
    every tool call that arrived without one. The extra body is sent verbatim,
    so the effort travels there as well for proxied profiles."""
    return {'reasoning_effort': effort} if proxied and effort else {}


def _stem(entry):
    """Profile name from a store listing entry, whether it is `name` or `name.json`."""
    return entry[:-5] if entry.endswith('.json') else entry


def profile_name(model, effort, switch, taken):
    """Readable, unique name for a generated profile: review-<model>[-<effort>][-reading].

    A numeric suffix resolves a clash with any existing agent or LLM profile;
    the caller matches profiles by content first, so a name is only chosen for
    a profile that does not exist yet.
    """
    slug = re.sub(r'[^A-Za-z0-9.]+', '-', model).strip('-.')[:36] or 'model'  # 7 + 36 + 7 + 8 + 4 <= 64 up to suffix -999
    base = 'review-' + slug + ('-' + effort if effort else '') + ('-reading' if switch else '')
    name, n = base, 2
    while name in taken:
        name = f'{base}-{n}'; n += 1
    return name


def selection_parts(selection):
    """The provider and model of a selection that has the shape of one: {provider, model[, effort]}
    with a `kind:name` provider (both parts non-empty), a model that is non-empty text and an
    effort that is text or absent. Anything else is a malformed request, which no reload or new
    choice repairs. The settings service asks this first too."""
    if not isinstance(selection, dict) or not {'provider', 'model'} <= set(selection) <= {'provider', 'model', 'effort'}:
        raise ValueError('Expected provider, model and optional effort')
    provider, model = selection['provider'], selection['model']
    if not isinstance(provider, str) or not isinstance(model, str) or not model:
        raise ValueError('Invalid selection')
    kind, _, name = provider.partition(':')
    if not kind or not name or not isinstance(selection.get('effort'), (str, type(None))):
        raise ValueError('Invalid selection')
    return provider, model


def validated(selection, switch=False, discovered=None):
    """A selection's provider, model and effort, checked against what its provider advertises
    now. Writes nothing. `discovered` keeps each provider's model list across the roles of one
    request."""
    provider, model = selection_parts(selection)
    effort = normalize_effort(provider, selection.get('effort'))
    if switch and provider.startswith('acp:'):
        raise ValueError('Reasoning profiles need an API provider')
    discovered = {} if discovered is None else discovered
    if provider not in discovered:
        discovered[provider] = discover(provider)['models']
    advertised = {m['id']: m for m in discovered[provider]}
    if model not in advertised:
        raise Refused('model', 'Model is not advertised by this provider')
    if effort is not None and effort not in advertised[model].get('efforts', [effort]):
        raise Refused('effort', 'Reasoning effort is not available for this model')
    return provider, model, effort


def prepare_all(requests):
    """The profiles of every role of one save, in the order asked. Each provider is asked for
    its models once; every role is checked against that list before the first profile is
    written, and the profiles are then made from the same list. A role the provider refuses
    therefore leaves no other role's new profile behind, also when the provider's list
    changes during the save."""
    if not isinstance(requests, list) or not all(isinstance(item, dict) for item in requests):
        raise ValueError('Expected a list of selections')
    asked = [(item.get('selection'), bool(item.get('switch', False))) for item in requests]
    discovered = {}
    for index, (selection, switch) in enumerate(asked):
        try:
            validated(selection, switch, discovered)
        except Refused as refused:  # the caller names the role by its place in the request
            refused.index = index
            raise
    return {'profiles': [prepare(selection, switch, discovered)['profile'] for selection, switch in asked]}


def prepare(selection, switch=False, discovered=None):
    """Reuse matching profiles; otherwise create a new immutable launch choice.

    `selection` is {provider, model[, effort]}. `switch` asks for the reading
    profile of combined mode: an OpenHands-kind agent with the switch_llm tool.
    `discovered` is the model lists the roles of one save share (see `prepare_all`).
    """
    from openhands.sdk.profiles import validate_agent_profile, save_profile_preserving_identity
    from openhands.sdk.llm import LLM
    provider, model, effort = validated(selection, switch, discovered)
    if kind_of(provider) == 'profile':  # several hand-made profiles with one endpoint and key are one source
        provider = 'profile:' + canonical_source(provider.split(':', 1)[1])
    wanted = {'provider': provider, 'model': model, 'effort': effort}
    known = selections()
    cipher, connections, llms = stores()
    agents = agent_store()
    kind, source = provider.split(':', 1)
    dialect = 'openai'
    if kind == 'profile':
        proxied = bool(llms.load(source, cipher=cipher, resolve_provider=False).base_url)
    elif kind == 'connection':
        connection = connections.get(source, cipher=cipher)
        dialect = connection_dialect(connection)
        proxied = dialect == 'openai' and bool(connection.base_url)  # litellm speaks to Anthropic itself
    else:
        proxied = False
    for name, existing in known.items():
        if {k: existing[k] for k in wanted} != wanted or existing['switch'] != bool(switch):
            continue
        if kind != 'acp':  # a variant saved under the other prefix is left alone, never reused
            try:
                saved = llms.load(agents.load(name).llm_profile_ref, cipher=cipher, resolve_provider=False)
            except (ValueError, FileNotFoundError):
                continue
            if saved.model != model_string(model, proxied, dialect):
                continue
            if (getattr(saved, 'litellm_extra_body', None) or {}).get('reasoning_effort') != effort_body(effort, proxied).get('reasoning_effort'):
                continue  # a proxied variant without the effort in its extra body cannot run tool calls
        return {'profile': name}
    check_profile_room(agents, llms, needs_llm=kind != 'acp')
    taken = set(known) | {_stem(f) for f in agents.list()} | {_stem(f) for f in llms.list()}
    name = profile_name(model, effort, switch, taken)
    template = next((n for n, s in known.items() if s['provider'] == provider), None)
    if kind == 'acp':
        payload = agents.load(template).model_dump(mode='json') if template else {
            'agent_kind': 'acp', 'acp_server': source}
        payload['acp_model'] = model + ('/' + effort if effort else '')
        if 'acp_effort' in payload:  # copied from the template; the SDK lets it win over the id's suffix
            payload['acp_effort'] = None
    else:
        if kind == 'profile':
            llm = llms.load(source, cipher=cipher, resolve_provider=False)
            extra = dict(getattr(llm, 'litellm_extra_body', None) or {}, **effort_body(effort, proxied))
            llm = llm.model_copy(update={'model': model_string(model, proxied), 'reasoning_effort': effort, 'litellm_extra_body': extra})
        else:
            llm = LLM(model=model_string(model, proxied, dialect), provider_connection_id=source, reasoning_effort=effort,
                      litellm_extra_body=effort_body(effort, proxied))
        # An existing inline-key profile stays in Canvas's existing LLM store.
        try:
            stored = llms.load(name, cipher=cipher, resolve_provider=False)
        except FileNotFoundError:
            llms.save(name, llm, include_secrets=True, cipher=cipher, max_profiles=PROFILE_LIMIT)
        else:
            if stored.model_dump(mode='json') != llm.model_dump(mode='json') or stored.api_key != llm.api_key:
                raise ValueError('Generated LLM profile name already in use')
        payload = {'agent_kind': 'openhands', 'llm_profile_ref': name, **switch_fields(switch)}
    payload.update(name=name)
    payload.pop('id', None)
    payload.pop('revision', None)
    with agents.lock():
        try:
            agents.load(name)
        except FileNotFoundError:
            save_profile_preserving_identity(agents, validate_agent_profile(payload), max_profiles=PROFILE_LIMIT)
        else:
            raise ValueError('Generated agent profile name already in use')
    return {'profile': name}


class TokenRequired(ValueError):
    """An edited provider URL points to another origin: its stored key is not sent there."""


def connection_url(connection):
    """The URL a stored connection's key belongs to (OpenAI's or Anthropic's default when it has none)."""
    if not connection.base_url and getattr(connection, 'provider', None) == 'openai':
        return 'https://api.openai.com/v1'
    if not connection.base_url and getattr(connection, 'provider', None) == 'anthropic':
        return 'https://api.anthropic.com'
    return connection.base_url


def origin(url):
    """(scheme, host, port) of a URL, the port made explicit; None when it has no host."""
    parts = urlsplit(url or '')
    scheme = (parts.scheme or '').lower()
    try:
        port = parts.port or {'http': 80, 'https': 443}.get(scheme)
    except ValueError:
        return None
    return (scheme, parts.hostname.lower(), port) if parts.hostname else None


def discover(provider):
    if provider not in {p['id'] for p in inventory()['providers']}:
        raise ValueError('Unknown provider')
    kind, name = provider.split(':', 1)
    if kind == 'acp':
        binary = {'claude-code': 'claude-agent-acp', 'codex': 'codex-acp'}[name]
        models, options = asyncio.run(acp_models(shutil.which(binary))), effort_options(provider)
        for model in models:  # a model's efforts: those the app can save, in its order; none where the provider has no choice
            listed = model.pop('efforts', None)
            if listed is not None and options:
                model['efforts'] = [effort for effort in options if effort in listed]
        return {'models': models}
    cipher, connections, profiles = stores()
    dialect = 'openai'
    if kind == 'connection':
        connection = connections.get(name, cipher=cipher)
        url, key, dialect = connection_url(connection), connection.api_key_value(), connection_dialect(connection)
    else:
        profile = profiles.load(name, cipher=cipher)
        url = profile.base_url
        key = profile.api_key.get_secret_value() if profile.api_key else None
    if not key:
        raise ValueError('Provider credential unavailable')
    return {'models': api_models(url, key, dialect)}


# The request shapes a connection test accepts: a saved provider, a saved connection with
# an edited URL (and optionally a new token), or an unsaved endpoint with its token.
PROBE_SHAPES = (frozenset({'provider'}), frozenset({'provider', 'base_url'}),
                frozenset({'provider', 'base_url', 'api_key'}), frozenset({'base_url', 'api_key'}))


def probe_shape(request):
    """The shape of a valid connection-test request; ValueError for anything else."""
    if not isinstance(request, dict) or frozenset(request) not in PROBE_SHAPES:
        raise ValueError('Invalid probe')
    if not all(isinstance(v, str) and v for v in request.values()):
        raise ValueError('Invalid probe')
    return frozenset(request)


def probe(request):
    """Read-only connection check; never return provider error bodies or secrets."""
    try:
        shape = probe_shape(request)
        if shape == {'provider'}:
            models = discover(request['provider'])['models']
        elif 'provider' in shape:
            if not request['provider'].startswith('connection:'):
                raise ValueError('Only provider connections can be edited')
            cipher, connections, _ = stores()
            connection = connections.get(request['provider'].split(':', 1)[1], cipher=cipher)
            if connection is None:
                raise ValueError('Unknown provider')
            # The stored key belongs to the stored endpoint: it is reused only for the same origin
            # (scheme, host and port). A URL typed for another origin needs its own token.
            saved = origin(connection_url(connection))
            if 'api_key' not in request and (saved is None or origin(request['base_url']) != saved):
                raise TokenRequired()
            models = api_models(request['base_url'], request.get('api_key') or connection.api_key_value(),
                                connection_dialect(connection))
        else:
            models = api_models(request['base_url'], request['api_key'])
        if not models:
            return {'ok': False, 'message': 'Connected, but the provider returned no models.'}
        return {'ok': True, 'models': models}
    except TokenRequired:
        return {'ok': False, 'message': 'The API base URL points to another host. Enter the API token for it; '
                'the saved token is only used with its own host.'}
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            message = 'Authentication rejected. Check the API token and its permissions.'
        elif error.code == 429:
            message = 'The provider is rate-limiting requests. Try again later.'
        elif error.code in (301, 302, 303, 307, 308):
            message = 'The endpoint redirects requests. Enter its final API base URL.'
        elif error.code == 404:
            message = 'Model endpoint not found. Check the API base URL.'
        else:
            message = 'The provider returned an HTTP error. Try again later or check its endpoint.'
        return {'ok': False, 'message': message}
    except (TimeoutError, asyncio.TimeoutError):
        return {'ok': False, 'message': 'Connection timed out. Try again or check the endpoint.'}
    except Exception:
        return {'ok': False, 'message': 'Could not discover models. Check the endpoint, token, or account login.'}

def main(request, proc_root='/proc'):
    """Run one action. The running agent server's environment (its cipher key and storage
    paths) is put in place first, so every store opens with the server's own key; when
    that server cannot be identified, nothing runs (fails closed)."""
    os.environ.update(server_environment(proc_root))
    action = request['action']
    if action == 'inventory':
        return inventory()
    if action == 'models':
        return discover(request['provider'])
    if action == 'probe':
        return probe(request['request'])
    if action == 'prepare_all':
        return prepare_all(request['selections'])
    if action == 'prepare':
        return prepare(request['selection'], switch=bool(request.get('switch', False)))
    raise ValueError('Unknown action')


def answer(request):
    """The document and exit status this helper prints for one request. On failure only fixed
    text leaves it (provider responses and SDK exceptions may contain credentials); a full
    profile store is reported with its counts, as `profile-limit`, and a selection the provider
    does not offer now as `refused` with its fixed reason, so the user can act on either."""
    try:
        return main(request), 0
    except ProfileLimit as error:
        return {'error': 'profile-limit', 'message': str(error)}, 0
    except Refused as error:
        return {'error': 'refused', 'reason': error.reason, 'index': error.index}, 0
    except Exception:
        return {'error': 'Discovery failed. Check provider credentials, URL, and account login in Canvas.'}, 1


if __name__ == '__main__':
    import sys
    os.environ['OPENHANDS_SUPPRESS_BANNER'] = '1'
    try:
        request = json.load(sys.stdin)
    except Exception:
        request = None  # answered as a failed request below
    document, status = answer(request)
    print(json.dumps(document))
    sys.exit(status)
