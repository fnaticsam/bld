"""The services that keep bld running: systemd user units on Linux, launchd jobs in the login session on a Mac."""
import contextlib
import hashlib
import http.client
import json
import os
import plistlib
import pwd
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from bldlib import caller, lanes, procs, store

MAC = sys.platform == 'darwin'
UNIT = 'bld.service'
COUNTER, TIMER, TELEMETRY = 'bld-telemetry.service', 'bld-telemetry.timer', 'fan.bld.telemetry'
WAIT = 60
REPLY = 5  # Seconds that the window has for each answer.
ASK = '/api/bld-asks'  # No window has this path, so asking changes nothing. Its two answers to a program on this computer:
SHUT, OPEN = (403, b'Open this at its https address, on a paired device.'), (404, b'{"error":"Unknown endpoint"}')
BY_ITSELF = "will start by itself after a login on the Mac's own screen."
REFUSED = re.compile(r'This project (is already open without|opens only to) paired devices|ULTIMATE_REQUIRE_GATE must be ')  # How the window begins these lines.
WINDOW, LANES = 'fan.bld.window', 'fan.bld.lanes'
LOADERS = 'LD_PRELOAD', 'LD_LIBRARY_PATH', 'LD_AUDIT'  # `env -i` drops every variable, but these would load code into `env` itself.


def places():
    """Where programs are looked for. A shell over ssh does not name Homebrew's folder."""
    return os.pathsep.join(dict.fromkeys([*filter(os.path.isabs, os.environ.get('PATH', os.defpath).split(os.pathsep)), _home('.local/bin'), *['/opt/homebrew/bin'] * MAC, '/usr/local/bin']))


def program(name):
    return shutil.which(name, path=places())


def run(*command, limit=30, **more):
    """The finished command, with `more` in its environment, or a failed one after `limit` seconds. Its words never reach a log, because an error can quote private text."""
    try:
        return subprocess.run([program(command[0]) or command[0], *command[1:]], stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', errors='replace', timeout=limit,
                              env={**os.environ, 'PATH': places(), **more})
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(command, 127, '', '')


def npm_install(package):
    """The line that installs a package for every shell. Node from a Linux package keeps those in a folder of root's."""
    with tempfile.TemporaryDirectory() as place:  # npm writes a log each time it is asked. That must not land in the person's home.
        folder = run('npm', 'root', '-g', npm_config_cache=place).stdout.strip()
    while folder and not os.path.exists(folder):
        folder = os.path.dirname(folder)
    # Without npm yet, it comes with the Node that `bld check` names.
    allowed = os.access(folder, os.W_OK) if folder else MAC
    return f'{"" if allowed else "sudo "}npm install -g {package}'


def _systemd(*arguments):
    return run('systemctl', '--user', *arguments, XDG_RUNTIME_DIR=os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')


def _job(label):
    return f'gui/{os.getuid()}/{label}'


def _home(*parts):
    return os.path.join(os.path.expanduser('~'), *parts)


def _quoted(text, dollar=False):
    text = text.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%')
    return '"' + (text.replace('$', '$$') if dollar else text) + '"'


def log():
    return os.path.join(store.home(), 'window.log')


def user_home():
    """The home that the window's own Ultimate uses. It never reads the owner's extensions, trust or settings."""
    return os.path.join(os.path.realpath(store.home()), 'user')


def data(project):
    """Where the window keeps its own chats and settings. The name is the one that Ultimate gives a project."""
    return os.path.join(user_home(), '.ultimate/projects', f'{os.path.basename(project)}-{hashlib.sha256(project.encode()).hexdigest()[:8]}')


def _closed(path, projects):
    """Whether a program or folder is one that only its owner can change, and no project brings along."""
    real = os.path.realpath(path)
    inside = any(os.path.commonpath([real, folder]) == folder for folder in projects)
    return os.path.isabs(path) and path.isprintable() and os.path.exists(real) and not inside and not os.stat(real).st_mode & 0o022


def programs(node, projects):
    """What the window starts by name, beside the system's own programs. Each gets a link in a folder of bld's, so no shared folder is searched."""
    chosen = {'node': node, **{name: program(name) for name in ('git', 'tmux')}}
    return {name: path for name, path in chosen.items() if path and _closed(path, projects)}


def _environment(projects):
    """Every name a service gets. Nothing comes along from the shell or the login session."""
    system = [folder for folder in ('/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin') if os.path.isdir(folder) and _closed(folder, projects)]
    folders = [os.path.join(user_home(), 'bin'), *system]
    user = pwd.getpwuid(os.getuid())
    return {'PATH': os.pathsep.join(folders), 'HOME': os.path.expanduser('~'), 'USER': user.pw_name, 'LOGNAME': user.pw_name,
            'SHELL': user.pw_shell or '/bin/sh', 'LANG': 'en_US.UTF-8' if MAC else 'C.UTF-8',
            # 65537 is the Mac's own number for this user's private temporary folder.
            **({'TMPDIR': os.confstr(65537)} if sys.platform == 'darwin' else {'XDG_RUNTIME_DIR': f'/run/user/{os.getuid()}'}),
            'BLD_HOME': os.path.realpath(store.home())}


def gate():
    """On a Mac the window's core refuses everybody but a paired device. This stands in the job, not in a settings file that agents edit."""
    return {'ULTIMATE_REQUIRE_GATE': '1', 'ULTIMATE_BLD': os.path.join(os.path.realpath(store.home()), 'program/bld')}


def missing_gate():
    """The names that the Mac's job for the window does not set as it should."""
    try:
        with open(_home('Library/LaunchAgents', WINDOW + '.plist'), 'rb') as file:
            given = plistlib.load(file)['ProgramArguments']
    except (OSError, ValueError, KeyError, plistlib.InvalidFileException):
        given = []
    return [name for name, value in gate().items() if f'{name}={value}' not in given]


def files(node, release, project, projects, gemini=None):
    """The service files as {path: text}. `bin/ultimate.ts` in a release folder is the one shape that caller.py accepts.

    `env -i` drops what systemd or launchd pass on, and then becomes Node itself, so the service's main process is Node.
    """
    clean = ['/usr/bin/env', '-i']
    if not _closed(node, projects):
        raise store.Refused('unsafe_node', f'{node} lies in a project, or others may write it. Install Node 26 for the whole computer, then run bld setup again.')
    small, claude = _environment(projects), program('claude')
    window = {**small, 'ULTIMATE_USER_HOME': user_home(), 'ULTIMATE_HOME': data(project),
              'ULTIMATE_BUILTIN_EXTENSIONS': '1', **({'PI_CLAUDE_CODE_COMMAND': claude} if claude and _closed(claude, projects) else {})}
    if gemini:
        window['GEMINI_CLI_HOME'] = gemini
    if MAC:
        window.update(gate())
    command = [*clean, *(f'{name}={value}' for name, value in window.items()),
               node, caller.SHUT, os.path.join(release, 'bin/ultimate.ts'), project, '--no-open']
    if not all(one.isprintable() for one in command):
        raise store.Refused('unsafe_path', 'A folder name on the way to bld or Node holds a line break or another hidden character. Rename that folder.')
    if not MAC:
        folder = os.path.join(os.environ.get('XDG_CONFIG_HOME') or _home('.config'), 'systemd/user')
        return {os.path.join(folder, UNIT): '\n'.join([
            '[Unit]', "Description=bld's window", 'After=network-online.target', '',
            '[Service]', 'UnsetEnvironment=' + ' '.join(LOADERS),
            'ExecStart=' + ' '.join(_quoted(one, dollar=True) for one in command),
            'Restart=on-failure', 'RestartSec=5', 'KillMode=mixed', 'TimeoutStopSec=30', 'Delegate=yes', 'DelegateSubgroup=core', 'LimitCORE=0', '',
            '[Install]', 'WantedBy=default.target', ''])}

    window = _agent(WINDOW, command, {'SuccessfulExit': False}, ExitTimeOut=30, StandardOutPath=log(), StandardErrorPath=log())  # Seconds to take its address away. launchd's own are 20.
    return {**window, **lanes_file(projects)}


def _agent(label, arguments, keep, **more):
    text = plistlib.dumps({'Label': label, 'ProgramArguments': arguments, 'RunAtLoad': True, 'KeepAlive': keep, 'LimitLoadToSessionType': 'Aqua', 'ProcessType': 'Interactive', **more})
    return {_home('Library/LaunchAgents', label + '.plist'): text.decode()}


def telemetry_job(path):
    return os.path.basename(path) in (COUNTER, TIMER, TELEMETRY + '.plist')


def telemetry_files(projects):
    small = _environment(projects)
    for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'GEMINI_CLI_HOME'):
        if os.environ.get(name):
            small[name] = os.path.abspath(os.environ[name])
    command = ['/usr/bin/env', '-i', *(f'{name}={value}' for name, value in small.items()),
               sys.executable, '-IS', os.path.join(small['BLD_HOME'], 'program/bld'), 'telemetry', 'count']
    if not all(one.isprintable() for one in command):
        raise store.Refused('unsafe_path', 'A folder name for Telemetry holds a hidden character. Rename that folder.')
    if MAC:
        return _agent(TELEMETRY, command, False, StartInterval=300, Nice=15, ProcessType='Background',
                      StandardOutPath='/dev/null', StandardErrorPath='/dev/null', HardResourceLimits={'Core': 0})
    folder = os.path.join(os.environ.get('XDG_CONFIG_HOME') or _home('.config'), 'systemd/user')
    return {
        os.path.join(folder, COUNTER): '\n'.join([
            '[Unit]', 'Description=bld Telemetry', '', '[Service]', 'Type=oneshot', 'Nice=15', 'TimeoutStartSec=120',
            'NoNewPrivileges=yes', 'RestrictAddressFamilies=AF_UNIX', 'LimitCORE=0', 'StandardOutput=null', 'StandardError=null',
            'UnsetEnvironment=' + ' '.join(LOADERS), 'ExecStart=' + ' '.join(_quoted(one, dollar=True) for one in command), '']),
        os.path.join(folder, TIMER): '\n'.join([
            '# ' + small['BLD_HOME'] + '/', '[Unit]', 'Description=Count for bld Telemetry every five minutes', '', '[Timer]', 'OnStartupSec=1s', 'OnUnitActiveSec=5min',
            'AccuracySec=10s', '', '[Install]', 'WantedBy=timers.target', ''])}


def start_telemetry():
    fix = 'Telemetry did not start. Run: bld telemetry on'
    if MAC:
        if not screen():
            raise store.Refused('service', f'Telemetry {BY_ITSELF}')
        stop_telemetry()
        # A bootout can return before launchd has released the label.
        until = time.monotonic() + 5
        while True:
            done = run('launchctl', 'bootstrap', f'gui/{os.getuid()}', _home('Library/LaunchAgents', TELEMETRY + '.plist'))
            if not done.returncode or time.monotonic() >= until:
                return _need(done, fix)
            time.sleep(0.25)
    else:
        for step in (['daemon-reload'], ['enable', TIMER], ['restart', TIMER]):
            _need(_systemd(*step), fix)


def stop_telemetry(disable=False):
    fix = 'Telemetry did not stop. Run again: bld telemetry off'
    if MAC:
        seen = run('launchctl', 'print', _job(TELEMETRY))
        if seen.returncode not in NO_JOB:
            _need(seen, fix)
            _need(run('launchctl', 'bootout', _job(TELEMETRY)), fix)
        return
    for unit in (TIMER, COUNTER):
        done = _systemd('stop', unit)
        if done.returncode and _systemd('is-active', unit).stdout.strip() not in ('inactive', 'unknown', 'failed'):
            raise store.Refused('service', fix)
    if disable and _systemd('cat', TIMER).returncode == 0:
        _need(_systemd('disable', TIMER), fix)


def lanes_file(projects):
    """The Mac's job that holds the lanes, as {path: text}. Linux needs none. It is all that runs on a computer that only joined another one."""
    return _agent(LANES, ['/usr/bin/env', '-i', *(f'{name}={value}' for name, value in _environment(projects).items()), *lanes.server_command()], True) if MAC else {}


NO_JOB = 112, 113, 125  # From `launchctl print`: no login session on the screen, or no such job in it.


def _loaded(label):
    return run('launchctl', 'print', _job(label)).returncode == 0


def screen():
    """Whether somebody has logged in on the Mac's own screen. Before that no job of the user's runs, and none can be started.
    launchctl says no with 125, "Domain does not support specified action", or 112, "Could not find specified domain".
    Any other failure says nothing about a login."""
    return run('launchctl', 'print', f'gui/{os.getuid()}').returncode not in (112, 125)


def _need(done, fix):
    if done.returncode:
        raise store.Refused('service', fix)


def start(window=True):
    """Start the window, or start it again with its new files. The Mac's lanes job is never restarted: it holds the lanes. Without `window` only that job is started."""
    if not MAC:
        if not window:
            return
        look = 'The window did not start. Look at: systemctl --user status ' + UNIT
        for step in (['daemon-reload'], ['enable', UNIT], ['restart', UNIT]):
            _need(_systemd(*step), look)
        return
    if not screen():
        raise store.Refused('service', f'The window {BY_ITSELF} Nobody has logged in there yet.')
    look = "The window did not start. Open Terminal on the Mac's own screen and run: bld service start"
    for label in (LANES, WINDOW) if window else (LANES,):
        if _loaded(label):
            if label == LANES:
                continue
            _leave('bld service start')
        if not os.path.exists(_home('Library/LaunchAgents', label + '.plist')):
            raise store.Refused('service', f'The file that starts {label} is gone. Run: bld setup')
        if label == WINDOW:  # What stands before this line is from an earlier start.
            with open(os.open(log(), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'w', encoding='utf-8') as file:
                file.write('\n[info] bld: starts the window\n')
        _need(run('launchctl', 'bootstrap', f'gui/{os.getuid()}', _home('Library/LaunchAgents', label + '.plist')), look)


def main_process():
    """The number of the process that launchd started for the window, or 0 when none runs. An OSError when launchd does not say."""
    said = run('launchctl', 'print', _job(WINDOW))
    if said.returncode in NO_JOB:
        return 0
    found = re.search(r'^\s*pid = (\d+)', said.stdout, re.M)
    if said.returncode or not found and 'state = ' not in said.stdout:
        raise OSError('launchd does not say whether the window runs')
    return int(found[1]) if found else 0


def _main_process():
    try:
        return main_process()
    except OSError:
        return 0


def lock():
    """(port, process) of the window by its own lock, or (None, 0). After a crash an old one can stand there."""
    try:
        with open(os.path.join(data(os.path.join(os.path.realpath(store.home()), 'project')), 'ultimate.lock'), encoding='utf-8') as file:
            lock = json.load(file)
        return lock['port'], int(lock['pid'])
    except (OSError, ValueError, KeyError, TypeError):
        return None, 0


def _ports():
    """The window's ports: setup can have written a new one already, while the window still has the one in its lock."""
    from bldlib import changes
    said = [lock()[0]]
    with contextlib.suppress(store.Refused, AttributeError):
        said.append(changes.read_json(os.path.join(store.home(), 'settings.json')).get('port'))
    return {one for one in said if type(one) is int}


def served(limit=30):
    """What Tailscale serves here: {} when that is nothing or Tailscale is not installed, None when it does not say."""
    from bldlib import check  # Here, because check needs this part too.
    if not program('tailscale') and not os.path.exists(check.TAILSCALE_APP):
        return {}
    done = run(check.cli(), 'serve', 'status', '--json', limit=limit)
    try:
        said = json.loads(done.stdout) or {} if done.returncode == 0 else None
    except (ValueError, RecursionError):
        return None
    return said if isinstance(said, dict) else None


def by_hand(ports):
    """How a person looks for an address that leads to the window, and takes it away. Without `ports` bld does not know where the window was."""
    from bldlib import check
    return check.typed('serve status') + ''.join(f'\nIf an address there leads to {where}, take it away with the number at its end and the path beside it: {check.typed("serve --https=NUMBER --set-path=PATH off")}'
                                                 for where in [f'127.0.0.1:{port}' for port in sorted(ports)] or ["the window's port, and bld cannot tell which one that was"])


def _withdraw(ports):
    """Take the Mac's private address away and look that it is gone. Once the window's port is free, any program here can take it, and
    would get the phone's key through that address. Returns None, or why it may still be there and what helps."""
    from bldlib import check
    for tried in (False, True):
        serve = served()
        if serve is None:
            return 'Tailscale does not say whether the private address still leads to the window. Open the Tailscale app, then look with: ' + by_hand(ports)
        leads = check.paths(serve, ports)
        if leads:  # `off` does not take away one under an old name of this computer.
            old = check.old_names([name for name, _ in leads], check.tailscale('status', '--json'))
            leads = sorted({check.off(*one) for one in leads if one[0] not in old})
        if not leads:
            return None
        if tried:
            return 'The private address still leads to the window. Take it away with: ' + ' && '.join(map(check.typed, leads))
        for one in leads:
            run(check.cli(), *shlex.split(one))


def _entry(pid):
    words = procs.arguments(pid)
    if not words:
        raise OSError(f'cannot read the arguments of process {pid}')
    at = next((i for i in range(1, len(words)) if not caller.HARMLESS.fullmatch(words[i])), len(words))
    if at == len(words):
        return '', []
    entry = words[at]
    if not os.path.isabs(entry):
        folder = procs.folder(pid)
        if folder is None:
            raise OSError(f'cannot read the working folder of process {pid}')
        entry = os.path.join(folder, entry)
    return os.path.realpath(entry), words[at + 1:]


def _ours(pid):
    """The window's launcher names its project. A core may outlive that launcher."""
    window = os.path.join(os.path.realpath(store.home()), 'window', '')
    project = os.path.join(os.path.realpath(store.home()), 'project')
    with contextlib.suppress(OSError):
        entry, args = _entry(pid)
        if entry.startswith(window) and entry.endswith('/' + caller.LAUNCHER):
            return next((one for one in args if not one.startswith('-')), None) == project
        if entry.startswith(window) and entry.endswith('/' + caller.SERVER):
            parent = procs.parent(pid)
            if parent:
                with contextlib.suppress(OSError):
                    launcher, args = _entry(parent)
                    if launcher.startswith(window) and launcher.endswith('/' + caller.LAUNCHER):
                        return next((one for one in args if not one.startswith('-')), None) == project
            return procs.variable(pid, 'ULTIMATE_HOME') == data(project)
    return False


def _leave(again, anyway=False):
    """Stop the window on a Mac and wait until it has closed. `launchctl bootout` returns at once, while the window still writes files.
    systemd waits by itself for everything in the service. A running window is stopped only when its address is gone, or `anyway`.
    Returns what `_withdraw` said last."""
    main, rows, ports = _main_process(), procs.every(), _ports()
    held = [pid for pid, _, command in rows if pid == main or (('ultimate.ts' in command or 'main.ts' in command) and _ours(pid))]  # Also one that an earlier stop did not wait for.
    for one in held:
        held += [pid for pid, above, _ in rows if above == one and pid not in held]
    held = [(pid, procs.born(pid)) for pid in held]
    address = _withdraw(ports)
    if address and not anyway and (held or _loaded(WINDOW)):
        raise store.Refused('address', f'bld did not stop the window, because another program could then take its port and get the key of your phone. {address}\nThen run again: {again}')
    if _loaded(WINDOW):
        _need(run('launchctl', 'bootout', _job(WINDOW)), f'{WINDOW} did not stop. Run: launchctl bootout {_job(WINDOW)}')
    began, told = time.time(), False
    while _loaded(WINDOW) or any(procs.alive(*one) for one in held):
        waited, left = time.time() - began, ' '.join(str(pid) for pid, born in held if procs.alive(pid, born))
        if waited > lanes.CLOSING:
            raise store.Refused('service', f'The window has not closed after {lanes.CLOSING} seconds, so bld does not go on. '
                                + (f'Still running: process {left}. Wait, or end it with: kill {left}' if left else f'Look at: launchctl print {_job(WINDOW)}') + (f'\n{address}' if address else '') + f'\nThen run again: {again}')
        if waited > 3 and not told:
            told = True
            print('Waiting for the window to close. This can take up to a minute.', flush=True)
        time.sleep(0.1)
    return _withdraw(ports)  # The window can have put it back in the moment before it was told to stop.


def stop(anyway=False):
    """Stop the window. On a Mac this returns a line when its address may still be there."""
    if not MAC:
        if _systemd('cat', UNIT).returncode == 0:
            _need(_systemd('stop', UNIT), f'The window did not stop. Run: systemctl --user stop {UNIT}')
    else:
        return _leave('bld service stop', anyway)


def stop_line():
    """The system's own command that stops the window, for a person to copy, or none when there is no window: it would fail then."""
    if MAC:
        return [f'launchctl bootout {_job(label)}' for label in (TELEMETRY, WINDOW) if _loaded(label)]
    config = os.environ.get('XDG_CONFIG_HOME') or _home('.config')
    return [f'systemctl --user stop {unit}' for unit in (TIMER, COUNTER, UNIT) if os.path.lexists(os.path.join(config, 'systemd/user', unit))]


def end(paths, left, look=lambda: None):
    """For undo: stop what stands in setup's journal, for good. On a Mac the terminal server ends with its lanes.

    A service manager that does not answer is no proof that the service has ended, so then nothing goes on.
    `left` gets a line when the Mac's private address may still be there, also when this ends with a refusal.
    `look` comes directly before the end of the lanes, and refuses when one of them has no yes."""
    names = {os.path.basename(path) for path in paths}
    if UNIT in names:
        found, state = _systemd('cat', UNIT).returncode == 0, _systemd('is-active', UNIT).stdout.strip()
        if not found and state not in ('active', 'activating', 'inactive', 'failed', 'unknown'):
            raise store.Refused('service', f'systemd does not say whether the window runs. Nothing was deleted. Look at: systemctl --user status {UNIT}')
        if not found and state in ('active', 'activating'):  # Somebody deleted the file while the window ran.
            _need(_systemd('stop', UNIT), f'The window did not stop. Run: systemctl --user stop {UNIT}')
            _systemd('disable', UNIT)
        if found:
            _need(_systemd('disable', '--now', UNIT), f'The window did not stop. Run: systemctl --user disable --now {UNIT}')
    for label in (WINDOW, LANES):
        if label + '.plist' not in names:
            continue
        code = run('launchctl', 'print', _job(label)).returncode
        if code not in (0, *NO_JOB):
            raise store.Refused('service', f'launchd does not say whether {label} runs. Nothing was deleted. Look at: launchctl print {_job(label)}')
        if label == WINDOW:
            left += filter(None, [_leave('bld undo')])
        elif code == 0:
            look()
            _need(run('launchctl', 'bootout', _job(label)), f'{label} did not stop. Run: launchctl bootout {_job(label)}')


def forget():
    """Let systemd see that the service file is gone."""
    if not MAC:
        _systemd('daemon-reload')


def running():
    if not MAC:
        return _systemd('is-active', UNIT).stdout.strip() == 'active'
    return 'state = running' in run('launchctl', 'print', _job(WINDOW)).stdout


def holds(port):
    """Whether the window itself has this port: its lock names the port, and the service's main process or a child of it."""
    if MAC:
        main = _main_process()
    else:
        said = _systemd('show', '-p', 'MainPID', '--value', UNIT).stdout.strip()
        main = int(said) if said.isdigit() else 0
    named, pid = lock()
    return main > 0 and named == port and main in (pid, procs.parent(pid))


def _said(port, path='/'):
    """(status, start of the text) of the window's own answer to a plain request from this computer, or (None, b''). It follows no redirect."""
    if not holds(port):
        return None, b''
    asked = http.client.HTTPConnection('127.0.0.1', port, timeout=REPLY)
    try:
        asked.request('GET', path)
        answer = asked.getresponse()
        return answer.status, answer.read(200).strip()
    except (OSError, http.client.HTTPException):
        return None, b''
    finally:
        asked.close()


def answers(port):
    return (_said(port)[0] or 500) < 500


def gated(port):
    """Whether the running window opens only to a paired device, by its own answer: True, False, or None when it does not say.
    Its job can set the switch for a window that is too old to know it."""
    return {SHUT: True, OPEN: False}.get(_said(port, ASK))


def insist(port, known=False):
    """On a Mac: never leave a window running that opens without a paired device. With `known`, one that does not say is refused too."""
    paired = gated(port) if MAC else True
    if paired is False:
        before = '' if store.stopped in ('Nothing was changed.', 'Nothing was written.') else store.stopped
        store.stopped = f'This window opens without a paired device, and bld was just stopping it. See how it is with: bld check\n{before}'.rstrip()
        job, then = _home('Library/LaunchAgents', WINDOW + '.plist'), 'It does not start again at a login.'
        try:  # Else the next login starts it again. Setup writes it anew.
            os.unlink(job)
        except FileNotFoundError:
            pass
        except OSError as error:
            then = f'It starts again at the next login, because bld could not delete {job} ({error.strerror}). Make that folder writable for you, then run: rm {shlex.quote(job)}'
        try:
            ran, unknown = lanes.named(lanes.ending())
        except Exception as error:  # Whatever it is: a window that is open to anybody is stopped all the same.
            store.note_error('lanes', error)
            ran, unknown = [], 'the look at them failed'
        ended = (f'\nThese lanes were started from inside it and may have ended with it: {store.shown(", ".join(name for name, _ in ran))}. Their chats stay.' if ran else '') \
            + (f'\nbld cannot tell which {"other " if ran else ""}lanes ran in it, and those may have ended too: {unknown}.' if unknown else '')
        try:
            address = stop(anyway=True)
        except store.Refused as error:
            raise store.Refused('not_paired', f'This window opens without a paired device, and it still runs. {error}\n{then}')
        raise store.Refused('not_paired', f'This window opens without a paired device, so bld stopped it. {then}{ended}\n'
                                          + (f'{address}\n' if address else '') +
                                          'Its release is too old for this bld. Get the newest bld and run in its folder: ./bld setup')
    if paired is None and known:
        raise store.Refused('not_paired', 'The window does not say whether it opens only to paired devices. Wait a minute, then see why with: bld check')


def wait(port, tell=lambda: None):
    """Give a window that has just been started its time: about ten seconds, at most a minute. `tell` hears of each second."""
    print('Waiting for the window ', end='', flush=True)
    end, stopped = time.time() + WAIT, 0
    while time.time() < end and stopped < 5 and not answers(port):
        stopped = 0 if running() else stopped + 1
        print('.', end='', flush=True)
        tell()
        time.sleep(1)
    print()


def refusal():
    """Why the window refused to start, in its own words, or None. It writes that last and ends, so any later line means a later start."""
    if MAC:
        try:
            with open(log(), 'rb') as file:
                file.seek(max(0, os.fstat(file.fileno()).st_size - 4096))
                text = file.read().decode('utf-8', 'replace')
        except OSError:
            return None
    else:  # By this start's own number, so systemd's lines and earlier starts stay out.
        start = _systemd('show', '-p', 'InvocationID', '--value', UNIT).stdout.strip()
        text = run('journalctl', '--user', '-q', '--no-pager', '-o', 'cat', '-n', '5', f'_SYSTEMD_INVOCATION_ID={start}').stdout if start else ''
    last = (text.strip().splitlines() or [''])[-1]
    return store.shown(last[:1000]) if REFUSED.match(last) else None


def _taken(port):
    """Whether another program has the window's port. While the window closes, launchd knows it no more, but its lock still names it."""
    with socket.socket() as probe:
        if probe.connect_ex(('127.0.0.1', port)) or holds(port):
            return False
    named, pid = lock()
    return not (named == port and _ours(pid))


def state(port):
    """The window as one line for `check`, and on a Mac the terminal server as a second."""
    if MAC and not screen():
        return [{'part': part, 'state': 'off', 'text': f'{what} {BY_ITSELF}', 'fix': None}
                for part, what in (('window', 'The window'), ('terminals', "bld's own terminal server"))]
    see = f'tail -n 50 {log()}' if MAC else f'journalctl --user -u {UNIT} -n 50'
    taken = _taken(port)
    if taken:  # The window itself can be starting or ending right now.
        time.sleep(1)
        taken = _taken(port)
    silent = MAC and run('launchctl', 'print', _job(WINDOW)).returncode not in (0, 113)  # Then nobody knows whose port it is.
    well = not taken and running() and answers(port)
    why = None if well else refusal()
    stolen, serve = [], {}
    if MAC and taken and not silent:
        from bldlib import check  # Here, because check needs this part too.
        stolen = check.addresses(port, (serve := served(5)) or {})[0]
        old = check.old_names(stolen, check.tailscale('status', '--json')) if stolen else []
        stolen = [name for name in stolen if name not in old]  # `off` does not take those away.
    if stolen:
        away = ' && '.join(check.typed(check.off(name)) for name in stolen)
        found = [{'part': 'window', 'state': 'broken', 'text': f'Another program uses port {port}, and your private address leads to it. It may have the key of your phone, so every phone must be paired again.',
                  'fix': f'{away}. Then bld phone remove for every phone, and on each phone delete the Home Screen app and its website data. '
                         'Then bld setup, which gives the window another port, and bld phone add. More in docs/help.md'}]
    elif serve is None:
        found = [{'part': 'window', 'state': 'broken', 'text': f'Another program uses port {port}, and Tailscale does not say whether your private address leads to it. If it does, that program may have the key of your phone.',
                  'fix': f'Look with: {by_hand([port])}\nIf one leads there, every phone must be paired again: see docs/help.md. Then bld setup, which gives the window another port'}]
    elif why:
        found = [{'part': 'window', 'state': 'broken', 'text': f'The window refused to start. It says: {why}',
                  'fix': 'Do what it says, then run: bld service start' if 'already open' in why else 'bld setup'}]
    elif silent:
        found = [{'part': 'window', 'state': 'broken', 'text': 'launchd does not say whether the window runs.', 'fix': f'Wait a minute, then run: bld check. If it stays: launchctl print {_job(WINDOW)}'}]
    elif taken or not running():
        found = [{'part': 'window', 'state': 'broken', 'text': f'Another program uses port {port}, which belongs to the window.', 'fix': 'bld setup. It gives the window another port'}
                 if taken else
                 {'part': 'window', 'state': 'broken', 'text': 'The window is not running.', 'fix': f'bld service start. If it stops again: {see}'}]
    else:
        found = [{'part': 'window', 'state': 'working', 'text': f'It runs on port {port}.', 'fix': None} if well else
                 {'part': 'window', 'state': 'broken', 'text': 'It runs, but does not answer.', 'fix': f'Wait a minute. Then look at: {see}'}]
    return found + terminals('bld service start')


def terminals(fix):
    """The Mac's terminal server as a line for `check`."""
    if not MAC:
        return []
    if not screen():
        return [{'part': 'terminals', 'state': 'off', 'text': f"bld's own terminal server {BY_ITSELF}", 'fix': None}]
    up = _loaded(LANES)
    return [{'part': 'terminals', 'state': 'working' if up else 'broken', 'fix': None if up else fix,
             'text': "bld's own terminal server runs in your login session." if up else "bld's own terminal server is not running, so no lane can start."}]


def lingers():
    return run('loginctl', 'show-user', str(os.getuid()), '-p', 'Linger', '--value').stdout.strip() == 'yes'


def linger(on):
    return run('loginctl', 'enable-linger' if on else 'disable-linger').returncode == 0
