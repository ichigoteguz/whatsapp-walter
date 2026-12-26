"""Always-online optional Walter command controller; no WhatsApp access or model-provided argv."""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

PHASES = {'before', 'alongside', 'after'}
COMMAND = re.compile(r'[a-z][a-z0-9_-]{0,39}')
UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
STATES = {'online', 'offline', 'link_required'}
MAX_CONFIG = 65536

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def unpack(raw):
    if len(raw) > MAX_CONFIG:
        raise ValueError('configuration too large')
    value = json.loads(raw)
    if not isinstance(value, dict) or set(value) - {'relay_url', 'command_token', 'site', 'commands'}:
        raise ValueError('controller configuration')
    if not isinstance(value.get('relay_url'), str):
        raise ValueError('HTTPS relay origin required')
    url = value['relay_url'].rstrip('/')
    u = urlsplit(url)
    if u.scheme != 'https' or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
        raise ValueError('HTTPS relay origin required')
    token = value.get('command_token')
    if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{64}', token):
        raise ValueError('controller credential')
    headers = {'X-Walter-Command': token}
    if 'site' in value:
        site = value['site']
        if not isinstance(site, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', site):
            raise ValueError('site credential')
        headers['OAI-Sites-Authorization'] = 'Bearer ' + site
    definitions = value.get('commands')
    if not isinstance(definitions, dict) or not 1 <= len(definitions) <= 60:
        raise ValueError('command definitions')
    for name, spec in definitions.items():
        if not COMMAND.fullmatch(name) or not isinstance(spec, dict) or set(spec) != {'argv', 'phase', 'timeout_seconds'}:
            raise ValueError('command definition')
        argv = spec['argv']
        if not isinstance(argv, list) or not 1 <= len(argv) <= 32 or any(not isinstance(a, str) or not a or '\x00' in a or len(a) > 1024 for a in argv):
            raise ValueError('fixed argv')
        exe = Path(argv[0])
        if not exe.is_absolute() or (os.name == 'nt' and exe.suffix.lower() != '.exe'):
            raise ValueError('absolute executable required; Windows batch files are not supported')
        if spec['phase'] not in PHASES or type(spec['timeout_seconds']) is not int or not 1 <= spec['timeout_seconds'] <= 120:
            raise ValueError('phase or command timeout')
    return url + '/relay/commands/', headers, definitions

def request(base, headers, route, payload=None):
    if route not in {'presence', 'claim', 'complete', 'status'}:
        raise ValueError('unknown controller route')
    req = Request(base + route, data=json.dumps(payload or {}).encode('utf-8'),
                  headers={**headers, 'Content-Type': 'application/json'}, method='POST')
    # No redirects or ambient proxy credentials. TLS verification is the default.
    with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=8) as res:
        data = res.read(8193)
        if len(data) > 8192:
            raise ValueError('oversized controller response')
        val = json.loads(data)
        if not isinstance(val, dict):
            raise ValueError('invalid controller response')
        return val

def verified_claim(value):
    required = {'job_id', 'phase', 'command_id', 'claim', 'worker_state'}
    return (isinstance(value, dict) and set(value) == required
            and all(isinstance(value[k], str) for k in required)
            and UUID.fullmatch(value['job_id']) is not None
            and UUID.fullmatch(value['claim']) is not None
            and COMMAND.fullmatch(value['command_id']) is not None
            and value['phase'] in PHASES and value['worker_state'] in STATES)

def execute(value, definitions):
    if not verified_claim(value):
        return 'failed'
    spec = definitions.get(value['command_id'])
    if not spec or spec['phase'] != value['phase']:
        return 'failed'
    # No model or remote payload is interpolated into argv. Only checked opaque metadata
    # is exposed. The controller credential is read from stdin, never forwarded.
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        'PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP'
    } or k.startswith('LC_')}
    env.update(WALTER_JOB_ID=value['job_id'], WALTER_COMMAND_ID=value['command_id'],
               WALTER_COMMAND_PHASE=value['phase'], WALTER_WORKER_STATE=value['worker_state'])
    proc = None
    try:
        # Absolute executable, fixed argv, no shell, no stdin/output relay.
        proc = subprocess.Popen(spec['argv'], shell=False, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                cwd=str(Path(spec['argv'][0]).parent), env=env,
                                start_new_session=(os.name == 'posix'))
        try:
            return 'succeeded' if proc.wait(timeout=spec['timeout_seconds']) == 0 else 'failed'
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            if os.name == 'posix':
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.wait(timeout=5)
            return 'failed'
    except (OSError, subprocess.SubprocessError, ValueError):
        # No exceptions (potentially containing argv) are sent to the relay or stdout.
        return 'failed'

def serve(base, headers, definitions):
    stop = threading.Event()
    def heartbeat():
        while not stop.is_set():
            try:
                request(base, headers, 'presence')
            except Exception:
                pass
            stop.wait(8)
    # Require a verified initial handshake, then continue heartbeat while scripts run.
    if request(base, headers, 'presence').get('controller_authenticated') is not True:
        raise ValueError('controller handshake rejected')
    pulse = threading.Thread(target=heartbeat, daemon=True)
    pulse.start()
    try:
        while not stop.is_set():
            try:
                value = request(base, headers, 'claim')
                if value.get('idle') is True:
                    stop.wait(4)
                    continue
                if not verified_claim(value):
                    stop.wait(3)
                    continue  # never execute malformed data or retry unknown claims
                outcome = execute(value, definitions)
                completion = {k: value[k] for k in ('job_id', 'phase', 'claim')}
                # At-most-once execution. If acknowledgement is lost, relay lease expires;
                # never repeat a command or make a second claim for that same phase.
                request(base, headers, 'complete', {**completion, 'state': outcome})
            except Exception:
                stop.wait(3)
    finally:
        stop.set()
        pulse.join(timeout=9)

def main():
    try:
        base, headers, definitions = unpack(sys.stdin.read(MAX_CONFIG + 1))
        serve(base, headers, definitions)
    except KeyboardInterrupt:
        pass
    except Exception:
        print('Walter command controller: configuration or handshake failed.', file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
