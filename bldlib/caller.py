"""Whether this call comes from bld's own window. Only the window may store the owner's words.

This keeps agents out, also those the window itself started. It is no defence against a hostile program of the same user:
such a program can change bld.
"""
import os
import re
import subprocess

from bldlib import procs, store

# Kept here and not in a settings file, because any agent could edit that.
UNIT = 'bld.service'
JOB = 'fan.bld.window'
SERVER = 'server/main.ts'
LAUNCHER = 'bin/ultimate.ts'
# What these load runs inside the window's server and would pass for the owner's own window. New ones appear, so all but the known ones count.
LOADERS = re.compile('(NODE|OPENSSL|LD|DYLD)_(?!CHANNEL_FD$|CHANNEL_SERIALIZATION_MODE$|ENV$).*')
# Without it the signal USR1, which every program of this user can send, opens Node's inspector: a door for foreign code.
SHUT = '--disable-sigusr1'
# Node options that neither replace the entry file nor load another one.
HARMLESS = re.compile('--(disable-sigusr1|no-warnings|enable-source-maps|experimental-strip-types|experimental-transform-types'
                      '|disable-warning=.*|max-old-space-size=.*)')


def _run(*command, **environment):
    return subprocess.run(command, env={'LC_ALL': 'C', **environment}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=3, check=True, encoding='utf-8').stdout


def service_process():
    """The process that systemd or launchd itself started for the window."""
    if procs.MAC:
        found = re.search(r'^\tpid = (\d+)$', _run('/bin/launchctl', 'print', f'gui/{os.getuid()}/{JOB}'), re.M)
    else:
        found = re.search(r'^MainPID=(\d+)$', _run('/usr/bin/systemctl', '--user', 'show', '-p', 'MainPID', UNIT,
                                                   XDG_RUNTIME_DIR=f'/run/user/{os.getuid()}'), re.M)
    return int(found.group(1)) if found else 0


def _program(pid):
    if not procs.MAC:
        return os.readlink(f'/proc/{pid}/exe')
    # The first file a process maps is its own program.
    return re.search('^n(.*)$', _run('/usr/sbin/lsof', '-a', '-p', str(pid), '-d', 'txt', '-Fn'), re.M).group(1)


def _release(pid, entry):
    """The release folder of the window, when this process is Node running that release's own `entry`."""
    if os.path.basename(_program(pid)) not in ('node', 'nodejs'):
        return None
    variables = procs.environment(pid)
    if variables is None or any(LOADERS.fullmatch(name) and value for name, _, value in (one.partition('=') for one in variables)):
        return None
    words = procs.arguments(pid)[1:]
    given = next((one for one in words if not HARMLESS.fullmatch(one)), '')  # `--inspect` ends here too.
    if SHUT not in words[:words.index(given)]:
        return None
    path = os.path.realpath(os.path.join(procs.folder(pid), given))
    folder, name = os.path.split(path[:-len(entry) - 1])
    right = path.endswith('/' + entry) and re.fullmatch('[0-9a-f]{40}', name)
    return path[:-len(entry) - 1] if right and folder == os.path.realpath(os.path.join(store.home(), 'window')) else None


def _window():
    """The caller's parent must be the window's server: started by the service, or by the launcher the service started.

    An agent's shell can be a child of the server too, but the window starts it in a Unix session of its own, and a
    process can never go back. A second server started from such a shell has the wrong parent.
    """
    server = os.getppid()
    try:
        main = service_process()
        if main <= 1 or server <= 1:
            return False
        chain = [server] if server == main else [server, main]
        before = [(procs.parent(pid), procs.born(pid)) for pid in chain]
        release = _release(server, SERVER)
        if release is None or procs.session(server) != os.getsid(0) or None in [born for _, born in before]:
            return False
        if server != main and (before[0][0] != main or _release(main, LAUNCHER) != release):
            return False
        # Nothing was replaced by another process with the same number while we looked.
        return os.getppid() == server and before == [(procs.parent(pid), procs.born(pid)) for pid in chain]
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        return False


for_main = False  # Set by `bld far` alone, in its own process, once the seal was right and the owner's yes on this computer counts.


def who():
    """'window', 'main' or None. Only a door that main may use too asks this, so every other one stays shut for main."""
    return 'main' if for_main else 'window' if _window() else None


def allowed():
    return who() == 'window'
