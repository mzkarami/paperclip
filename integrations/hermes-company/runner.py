#!/usr/bin/env python3
"""Paperclip-owned company single-run bridge. Native runtime, no gateway.
Derived from packages/adapters/hermes/compat/hermes_runner.py.
"""
import argparse
import contextlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import tempfile
import inspect
import threading
import stat
from urllib.parse import urlsplit
from datetime import datetime, timezone
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

# Loaded only from an operator-managed file; never inferred from caller identity.
POLICY: dict = {}

UUID_PATTERN = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def verify_identity(env, opener=None):
    # Reject unlisted spellings; never send the identity token to caller URLs.
    if not all(env.get(k) for k in REQUIRED):
        raise BridgeError('missing run identity')
    if env['PAPERCLIP_API_URL'] not in POLICY['apiAliases'] or env['PAPERCLIP_COMPANY_ID'] != POLICY['companyId']:
        raise BridgeError('untrusted company or API URL')
    for key in ('PAPERCLIP_AGENT_ID', 'PAPERCLIP_RUN_ID'):
        if not re.fullmatch(UUID_PATTERN, env[key]):
            raise BridgeError('invalid identity format')
    request = Request(POLICY['apiBase'] + '/api/agents/me', headers={
        'Authorization': 'Bearer ' + env['PAPERCLIP_API_KEY'],
        'X-Paperclip-Run-Id': env['PAPERCLIP_RUN_ID'], 'Accept': 'application/json'})
    try:
        client = opener or build_opener(ProxyHandler({}), NoRedirect())
        with client.open(request, timeout=10) as response:
            if response.status != 200:
                raise BridgeError('identity authentication failed')
            payload = response.read(65537)
            if len(payload) > 65536:
                raise BridgeError('identity response oversized')
            identity = json.loads(payload)
        if not isinstance(identity, dict) or identity.get('id') != env['PAPERCLIP_AGENT_ID'] or identity.get('companyId') != POLICY['companyId']:
            raise BridgeError('authenticated identity mismatch')
    except Exception:
        raise BridgeError('identity authentication failed') from None
    return {k: env[k] for k in ('PAPERCLIP_COMPANY_ID', 'PAPERCLIP_AGENT_ID', 'PAPERCLIP_RUN_ID')}

class ToolReceipts:
    """Native completed-event outcomes only; never persist arguments/results.

    This is operational evidence, not tamper-proof auditing against the same OS user.
    Callback exceptions can be swallowed by Hermes, so failure is latched and checked.
    """
    def __init__(self, identity, root=None):
        root = Path(POLICY['receiptPath']) if root is None else Path(root)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root / (identity['PAPERCLIP_RUN_ID'] + '.jsonl')
        self.identity = dict(identity)
        self.failed = False
        self.successes = set()
        self.lock = threading.Lock()
        self.fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.fsync(self.fd)
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def progress(self, event, tool_name, *unused, **kw):
        if event != 'tool.completed' or tool_name not in frozenset(POLICY['receiptTools']):
            return
        with self.lock:
            try:
                error = kw.get('is_error')
                outcome = 'success' if error is False else 'error' if error is True else 'unknown'
                row = {'company_id': self.identity['PAPERCLIP_COMPANY_ID'],
                       'agent_id': self.identity['PAPERCLIP_AGENT_ID'],
                       'run_id': self.identity['PAPERCLIP_RUN_ID'],
                       'tool_name': tool_name, 'outcome': outcome,
                       'timestamp': datetime.now(timezone.utc).isoformat()}
                data = (json.dumps(row, sort_keys=True) + '\n').encode()
                if os.write(self.fd, data) != len(data):
                    raise OSError('short receipt write')
                os.fsync(self.fd)
                if outcome == 'success':
                    self.successes.add(tool_name)
            except Exception:
                self.failed = True

    def verify(self, require_reads=False):
        if self.failed or (require_reads and not frozenset(POLICY['receiptTools']) <= self.successes):
            raise BridgeError('required tool receipts unavailable')

    def close(self):
        os.close(self.fd)

REQUIRED = ('PAPERCLIP_API_KEY', 'PAPERCLIP_API_URL', 'PAPERCLIP_RUN_ID', 'PAPERCLIP_COMPANY_ID', 'PAPERCLIP_AGENT_ID')
STAGE = 'arguments'

class BridgeError(Exception):
    pass

def load_policy(path):
    """The service operator owns this file and its parent directories."""
    if not path or not Path(path).is_absolute():
        raise BridgeError('operator config path required')
    with open(path, 'rb') as stream:
        mode = os.fstat(stream.fileno())
        if not stat.S_ISREG(mode.st_mode) or mode.st_uid not in (0, os.geteuid()) or mode.st_mode & 0o022:
            raise BridgeError('unsafe operator config permissions')
        data = stream.read(65537)
    if len(data) > 65536:
        raise BridgeError('operator config oversized')
    try:
        cfg = json.loads(data)
        required = {'companyId', 'companyHome', 'runtimeSource', 'bootstrapHome',
                    'runRoot', 'receiptPath', 'apiBase', 'apiAliases', 'mcpMinima',
                    'receiptTools', 'model', 'provider', 'apiMode', 'companyEnv',
                    'maxTurns', 'timeoutSeconds'}
        if not isinstance(cfg, dict) or set(cfg) != required:
            raise ValueError()
        if not isinstance(cfg['companyId'], str) or not re.fullmatch(UUID_PATTERN, cfg['companyId']):
            raise ValueError()
        for key in ('companyHome', 'runtimeSource', 'bootstrapHome', 'runRoot', 'receiptPath'):
            if not isinstance(cfg[key], str) or not Path(cfg[key]).is_absolute():
                raise ValueError()
        def valid_url(value, paths):
            if not isinstance(value, str) or any(c.isspace() for c in value):
                return False
            u = urlsplit(value)
            return (u.scheme in ('http', 'https') and u.hostname and not u.username
                    and not u.password and not u.query and not u.fragment and u.path in paths)
        if not valid_url(cfg['apiBase'], ('',)):
            raise ValueError()
        if not isinstance(cfg['apiAliases'], list) or not cfg['apiAliases'] or any(not valid_url(v, ('', '/api')) for v in cfg['apiAliases']):
            raise ValueError()
        minima = cfg['mcpMinima']
        if not isinstance(minima, dict) or not minima or any(not re.fullmatch(r'[A-Za-z0-9_-]+', k) or type(v) is not int or v < 1 for k, v in minima.items()):
            raise ValueError()
        tools = cfg['receiptTools']
        if not isinstance(tools, list) or not tools or any(not isinstance(t, str) or not any(t.startswith('mcp__' + n + '__') for n in minima) or not re.fullmatch(r'[A-Za-z0-9_]+', t) for t in tools):
            raise ValueError()
        for key in ('model', 'provider', 'apiMode'):
            if not isinstance(cfg[key], str) or not cfg[key].strip():
                raise ValueError()
        if not isinstance(cfg['companyEnv'], list) or any(not isinstance(k, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]*', k) or k.startswith(('PAPERCLIP_', 'HERMES_', 'PYTHON', 'LD_')) or k in ('PATH', 'HOME', 'TMPDIR') for k in cfg['companyEnv']):
            raise ValueError()
        for key in ('maxTurns', 'timeoutSeconds'):
            if type(cfg[key]) is not int or cfg[key] < 1:
                raise ValueError()
        return cfg
    except (ValueError, TypeError, KeyError):
        raise BridgeError('invalid operator config') from None

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise BridgeError('invalid arguments')

def parse(argv):
    p = Parser(allow_abbrev=False)
    p.add_argument('command', choices=['chat', 'readiness'])
    p.add_argument('-q', '--query', default='')
    p.add_argument('-Q', '--quiet', action='store_true')
    p.add_argument('-m', '--model', default=None)
    p.add_argument('--provider', default=None)
    p.add_argument('--max-turns', type=int, default=None)
    p.add_argument('--source', choices=['tool'], default='tool')
    p.add_argument('-t', '--toolsets')
    p.add_argument('--yolo', action='store_true')
    p.add_argument('--require-read-receipts', action='store_true')
    a = p.parse_args(argv)
    a.model = a.model or POLICY['model']
    a.provider = a.provider or POLICY['provider']
    a.max_turns = a.max_turns if a.max_turns is not None else POLICY['maxTurns']
    if a.model != POLICY['model'] or a.provider != POLICY['provider']:
        raise BridgeError('unapproved model or provider')
    if not 1 <= a.max_turns <= POLICY['maxTurns'] or (a.command == 'chat' and not a.query.strip()):
        raise BridgeError('query or budget invalid')
    if a.toolsets and not re.fullmatch(r'[A-Za-z0-9_, -]+', a.toolsets):
        raise BridgeError('toolsets invalid')
    return a

@contextlib.contextmanager
def silent():
    old = logging.root.manager.disable
    logging.disable(sys.maxsize)
    saved = [os.dup(1), os.dup(2)]
    with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        try:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
            yield
        finally:
            for fd, backup in zip((1, 2), saved):
                os.dup2(backup, fd)
                os.close(backup)
            logging.disable(old)

def projection(raw, home, cwd, run_names):
    # Company behavior settings only; no gateway/platform/plugin lifecycle state.
    allowed = ('agent', 'compression', 'tool_output', 'tool_loop_guardrails',
               'display', 'context_file_max_chars', 'file_read_max_chars',
               'command_allowlist', 'approvals', 'browser')
    cfg = {k: raw[k] for k in allowed if k in raw}
    configured_auth = raw.get('auth', {}).get('shared_codex_auth_file', str(Path(POLICY['companyHome']) / 'auth.json'))
    if not isinstance(configured_auth, str) or not Path(configured_auth).is_absolute() or Path(configured_auth).name != 'auth.json':
        raise BridgeError('invalid company canonical auth path')
    cfg.update(model={'default': POLICY['model'], 'provider': POLICY['provider']},
               auth={'shared_codex_auth_file': configured_auth},
               fallback_providers=[], fallback_model={},
               plugins={'enabled': [], 'entries': {}},
               memory={'memory_enabled': False, 'user_profile_enabled': False},
               checkpoints={'enabled': False}, curator={'enabled': False},
               telemetry={'enabled': False}, skills={'external_dirs': [], 'inline_shell': False},
               security={'redact_secrets': True, 'allow_lazy_installs': False})
    cfg['terminal'] = {'backend': 'local', 'cwd': cwd, 'timeout': 60,
                       'auto_source_bashrc': False, 'shell_init_files': [],
                       'env_passthrough': list(run_names)}
    entries = raw.get('mcp_servers', {})
    if any(n not in entries or entries[n].get('enabled') is False for n in POLICY['mcpMinima']):
        raise BridgeError('required company MCP configuration absent')
    cfg['mcp_servers'] = {n: dict(entries[n], lazy=False) for n in POLICY['mcpMinima']}
    return cfg

def copy_skills(home):
    source = Path(POLICY['companyHome']) / 'skills'
    total = count = 0
    for base, dirs, files in os.walk(source, followlinks=False):
        dirs[:] = [d for d in dirs if not d.startswith('.') and not (Path(base)/d).is_symlink()]
        for name in files:
            src = Path(base)/name
            if name.startswith('.') or src.is_symlink():
                continue
            count += 1
            total += src.stat().st_size
            if count > 10000 or total > 100_000_000:
                raise BridgeError('skill copy limit')
            dst = home/'skills'/src.relative_to(source)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
    if not count:
        raise BridgeError('company skills absent')
    for name in ('SOUL.md', 'AGENTS.md'):
        src = Path(POLICY['companyHome'])/name
        if src.is_file():
            shutil.copyfile(src, home/name)
    return count

def require_mcp(status):
    by_name = {s['name']: s for s in status}
    if any(n not in by_name or not by_name[n].get('connected') or by_name[n].get('tools', 0) < POLICY['mcpMinima'][n] for n in POLICY['mcpMinima']):
        raise BridgeError('required MCP discovery failed')
    return {n: by_name[n]['tools'] for n in POLICY['mcpMinima']}

def run(a, resolver=None, agent_factory=None):
    global STAGE
    original = dict(os.environ)
    run_env = {k: v for k, v in original.items() if k.startswith('PAPERCLIP_')}
    identity = None
    STAGE = 'identity-authentication'
    identity = verify_identity(run_env)
    cwd = os.getcwd()
    STAGE = 'bootstrap'
    with silent():
        # PM selection belongs to the install, not the ephemeral profile.
        os.environ['HERMES_HOME'] = POLICY['bootstrapHome']
        os.environ['HERMES_DISABLE_LAZY_INSTALLS'] = '1'
        sys.path.insert(0, str(Path(POLICY['runtimeSource'])))
        import hermes_bootstrap
    Path(POLICY['runRoot']).mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='wake-', dir=Path(POLICY['runRoot'])) as temp, silent():
        home = Path(temp)
        os.environ.update(HERMES_HOME=str(home), HERMES_DISABLE_LAZY_INSTALLS='1',
                          PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(home),
                          TERMINAL_TEMP_DIR=str(home), TERMINAL_CWD=cwd, TERMINAL_ENV='local',
                          HERMES_SINGLE_QUERY_SESSION='1', HERMES_YOLO_MODE='true' if a.yolo else 'false')
        STAGE = 'bootstrap'
        sys.path.insert(0, str(Path(POLICY['runtimeSource'])))
        import hermes_bootstrap  # normal managed-runtime locks/leases are intentional
        import hermes_yaml as yaml
        from hermes_constants import set_hermes_home_override, reset_hermes_home_override
        token = set_hermes_home_override(home)
        agent = None
        receipts = None
        cleanup = None
        scope = multi = None
        try:
            STAGE = 'company-projection'
            raw = yaml.safe_load((Path(POLICY['companyHome'])/'config.yaml').read_text())
            from dotenv import dotenv_values
            # Load company environment in memory only. Do not copy .env or auth.
            company_env = {k: v for k, v in dotenv_values(Path(POLICY['companyHome'])/'.env').items() if v is not None}
            # Messaging and alternate inference credentials are not needed by this bridge.
            company_env = {k: v for k, v in company_env.items() if k in POLICY['companyEnv']}
            os.environ.update(company_env)
            os.environ.update(run_env)
            cfg = projection(raw, home, cwd, run_env)
            from hermes_cli.config import save_config, load_config
            save_config(cfg)
            skill_count = copy_skills(home)
            from agent.secret_scope import set_secret_scope, reset_secret_scope, set_multiplex_context, reset_multiplex_context
            multi = set_multiplex_context(True)
            scope = set_secret_scope({**company_env, **run_env}, profile_home=str(home))
            cfg = load_config()
            os.environ.update(run_env)
            from tools.env_passthrough import is_env_passthrough
            if not all(is_env_passthrough(k) for k in run_env):
                raise BridgeError('run environment passthrough failed')
            STAGE = 'mcp-discovery'
            from tools.mcp_tool_discovery import discover_mcp_tools, get_mcp_status
            from tools.mcp_tool_lifecycle import shutdown_mcp_servers
            cleanup = shutdown_mcp_servers
            discover_mcp_tools(allowed_mcp_names=list(POLICY['mcpMinima']))
            counts = require_mcp(get_mcp_status())
            STAGE = 'agent-import'
            from run_agent import AIAgent
            if a.command == 'readiness':
                return json.dumps({'ready': True, 'mcp_tools': counts, 'skill_files': skill_count,
                                   'model_called': False, 'auth_resolved': False, 'interpreter': sys.executable})
            STAGE = 'receipt-hook'
            if 'tool_progress_callback' not in inspect.signature(AIAgent).parameters:
                raise BridgeError('native receipt hook unavailable')
            receipts = ToolReceipts(identity)
            STAGE = 'auth-resolution'
            from hermes_cli.runtime_provider import resolve_runtime_with_fallback
            runtime, fallback = (resolver or resolve_runtime_with_fallback)(cfg, requested=a.provider, target_model=a.model)
            if fallback is not None or runtime.get('provider') != a.provider or runtime.get('api_mode') != POLICY['apiMode'] or not runtime.get('api_key'):
                raise BridgeError('company provider unavailable')
            from hermes_cli.tools_config import _get_platform_tools
            tools = a.toolsets.split(',') if a.toolsets else sorted(_get_platform_tools(cfg, 'cli'))
            tools = list(dict.fromkeys([*tools, *POLICY['mcpMinima']]))
            from hermes_cli.oneshot import _oneshot_clarify_callback
            STAGE = 'agent-construction'
            agent = (agent_factory or AIAgent)(model=a.model, max_iterations=a.max_turns,
                            **{k: runtime.get(k) for k in ('api_key', 'base_url', 'provider', 'requested_provider', 'api_mode', 'credential_pool', 'request_overrides')},
                            enabled_toolsets=tools, quiet_mode=True, platform='cli', cwd=cwd,
                            save_trajectories=False, verbose_logging=False, session_db=None,
                            skip_memory=True, skip_background_review=True, checkpoints_enabled=False,
                            fallback_model={}, ephemeral_system_prompt=original.get('HERMES_EPHEMERAL_SYSTEM_PROMPT'),
                            clarify_callback=_oneshot_clarify_callback,
                            tool_progress_callback=receipts.progress)
            STAGE = 'conversation'
            result = agent.run_conversation(a.query)
            if not isinstance(result, dict) or result.get('completed') is not True or any(result.get(k) for k in ('error', 'failed', 'partial', 'interrupted')):
                raise BridgeError('incomplete conversation')
            STAGE = 'receipt-verification'
            receipts.verify(a.require_read_receipts)
            answer = result.get('final_response')
            if not isinstance(answer, str) or not answer.strip() or re.search(r'^session_id:', answer, re.M):
                raise BridgeError('invalid final response')
            for value in [runtime.get('api_key'), *company_env.values(), run_env.get('PAPERCLIP_API_KEY')]:
                if value:
                    answer = answer.replace(value, '[REDACTED]')
            return answer
        finally:
            try:
                if agent is not None:
                    agent.close()
            finally:
                try:
                    if cleanup is not None:
                        cleanup()
                finally:
                    if scope is not None:
                        reset_secret_scope(scope)
                    if multi is not None:
                        reset_multiplex_context(multi)
                    reset_hermes_home_override(token)
                    if receipts is not None:
                        receipts.close()

def terminate(signum, frame):
    raise KeyboardInterrupt

def main(argv=None):
    global POLICY, STAGE
    argv = sys.argv[1:] if argv is None else argv
    if argv == ['--version']:
        print('paperclip-hermes-company 1')
        return 0
    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGALRM, terminate)
    try:
        STAGE = 'operator-config'
        POLICY = load_policy(os.environ.get('PAPERCLIP_HERMES_COMPANY_CONFIG'))
        signal.alarm(POLICY['timeoutSeconds'])
        STAGE = 'arguments'
        print(run(parse(argv)))
        return 0
    except (Exception, KeyboardInterrupt, SystemExit) as exc:
        print('paperclip company runner failed: stage=' + STAGE + ' type=' + type(exc).__name__, file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)

if __name__ == '__main__':
    sys.dont_write_bytecode = True
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)  # all owned resources closed before home deletion; no late atexit writes