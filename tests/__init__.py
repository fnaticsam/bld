"""Every test file imports this guard: no test reaches a live program or the person's own profile. A test that needs a program brings a stand-in, in a folder it made.
It cannot stop a child of a test that itself starts a live program by its full path or with an environment of its own."""
import atexit, os, pwd, re, shutil, sys, tempfile
LIVE, HARMLESS = 'claude codex tailscale sudo systemctl launchctl loginctl ssh tmux'.split(), {'ssh': '-G', 'tmux': '-S'}  # The one only prints, the other has a server of its own.
OWN = tempfile.tempdir = os.environ['TMPDIR'] = os.path.realpath(tempfile.mkdtemp())  # Whatever a test makes lies in here.
GUARD, SELF, ROOT = OWN + '/guard/', os.getpid(), os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CLOSED = tuple(os.path.join(one, '') for one in (*(os.path.join(home, name) for home in (os.path.expanduser('~'), pwd.getpwuid(os.getuid()).pw_dir) for name in ('.claude', '.codex', '.bld', '.ssh', '.ultimate')), os.environ.get('CLAUDE_CONFIG_DIR'), os.environ.get('BLD_HOME')) if one)
def refuse(what):
    print(what, file=open(GUARD + 'refused', 'a'))  # Code that hides the error does not hide this: the run ends with it.
    raise type('Live', (BaseException,), {})(f'This test wanted {what}')
def watch(event, about):  # Python calls this at each start of a program and each opened file, whichever name, path or environment was used.
    event in ('open', 'os.listdir', 'os.scandir') and isinstance(about[0], str) and os.path.join(about[0], '').startswith(CLOSED) and not about[0].startswith((ROOT, OWN)) and refuse(f'to open {about[0]}')
    if event in ('subprocess.Popen', 'os.posix_spawn', 'os.exec', 'os.system'):
        words = [os.fsdecode(one) for given in about[:2] for one in (given if isinstance(given, (list, tuple)) else [given])]
        path, folder = ((about[-1] if len(about) > 1 else None) or os.environ).get('PATH', os.defpath), os.fsdecode(event == 'subprocess.Popen' and about[2] or '')
        for one in {part for word in words for part in (word, *re.split(r'[\s;&|()\'"=]+', word))}:  # Also behind `sh -c` and `env`.
            found = shutil.which(os.path.join(folder, one) if '/' in one else one, path=path) if one in LIVE or '/' in one else None
            for way in found and {os.path.abspath(found), os.path.realpath(found)} or ():
                name = 'claude' if '/claude/versions/' in way else os.path.basename(way)
                if name in LIVE and (way.startswith(GUARD) or not way.startswith(OWN)) and not (HARMLESS.get(name) in words and OWN in ' '.join(words)):
                    refuse(f'to call {" ".join(words[1:])[:200]}')
def end():
    said = os.getpid() == SELF and (os.path.exists(GUARD + 'refused') and open(GUARD + 'refused').read(), shutil.rmtree(OWN, ignore_errors=True))[0]
    said and (print(f'tests/__init__.py refused:\n{said}', file=sys.stderr, flush=True), os._exit(1))
os.makedirs(OWN + '/home'), os.mkdir(GUARD), atexit.register(end), sys.addaudithook(watch)
[os.environ.pop(name) for name in list(os.environ) if re.match('CLAUDE|CODEX|TMUX|SSH_|BLD_|DBUS_|XDG_', name)], os.environ.update(PATH=GUARD[:-1] + os.pathsep + os.environ.get('PATH', os.defpath), HOME=OWN + '/home')
for name in (one for one in LIVE if one not in HARMLESS or shutil.which(one)):  # For what a test's own children start by name.
    print('#!/bin/sh\n' + (f'case " $* " in *" {HARMLESS[name]} "*) exec {shutil.which(name)} "$@";; esac\n' if name in HARMLESS else '') + f'echo "to call {name} $*" | tee -a {GUARD}refused >&2\nexit 99', file=open(os.open(GUARD + name, os.O_CREAT | os.O_WRONLY, 0o700), 'w'))
