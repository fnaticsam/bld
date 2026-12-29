"""What `bld check` looks at. Each finding is {'part', 'state', 'text', 'fix'}; it only reads, and it names a command instead of running it.

States: 'working', 'off', 'broken', 'note' for what only the owner can judge, and for a program 'missing' or 'old'.
"""
import ipaddress
import json
import os
import re
import shlex
import shutil
import socket
import time

from bldlib import changes, lanes, messages, phone, procs, questions, services, store, telemetry, ultimate
from bldlib.services import MAC, run

TAILSCALE_APP = '/Applications/Tailscale.app/Contents/MacOS/Tailscale'
CLAUDE_TRIED = '2.1.357'


def found(part, state, text, fix=None):
    return {'part': part, 'state': state, 'text': text, 'fix': fix}


# Programs

def _get(mac, apt, name):
    return mac if MAC else apt if services.program('apt-get') else f"Install {name} with your system's package manager"


def ultimate_there(chosen):
    if not chosen:
        return found('Ultimate', 'off', 'Pi Durable agents come with bld. You have not chosen them.')
    try:
        lanes._ultimate_program()
    except store.Refused:
        return found('Ultimate', 'missing', 'You chose Pi Durable agents, but the window they come with is missing or incomplete.', 'In the folder of bld, run: ./bld setup')
    return found('Ultimate', 'working', 'Pi Durable agents come with bld and are ready.')


def git_name(folders):
    """A hint when git refuses commits in a project because it knows no name and email: an Ultimate's helper then leaves its work uncommitted."""
    if services.program('git') and any(os.path.isdir(one) and run('git', '-C', one, 'var', 'GIT_COMMITTER_IDENT').returncode for one in folders):
        return found('git name', 'note', "Git does not know your name and email, so a Pi Durable agent's helpers cannot commit their work.",
                     'git config --global user.name "Your Name" && git config --global user.email you@example.com')


def homebrew(others):
    """The line for Homebrew, when the fix of another line needs it and this terminal does not find it. Else None."""
    if not MAC or shutil.which('brew') or not any((one['fix'] or '').startswith('brew ') for one in others):
        return None
    there = services.program('brew')
    if there:
        return found('Homebrew', 'off', "It is installed, but this terminal does not find it. Run this line here, and add it to your shell's profile (~/.zprofile).",
                     f'eval "$({shlex.quote(there)} shellenv)"')
    return found('Homebrew', 'missing', 'A line below needs it. After this command, run the lines that it prints under "Next steps".',
                 '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"')


def tools(agents, window=True):
    """(finding, whether setup can do without it) for each program. Node and pnpm are only for the window."""
    git = _get('brew install git', 'sudo add-apt-repository -y ppa:git-core/ppa && sudo apt-get install -y git', 'Git 2.54 or newer')
    node = _get('brew install node', 'curl -fsSL https://deb.nodesource.com/setup_26.x | sudo -E bash - && sudo apt-get install -y nodejs', 'Node 26')
    wanted = [
        ('Node', ['node', '--version'], '26', node, False),
        ('pnpm', ['pnpm', '--version'], '10', None, False),
        ('Python', ['python3', '--version'], '3.9', _get('xcode-select --install', 'sudo apt-get install -y python3', 'Python 3.9 or newer'), False),
        ('Git', ['git', '--version'], '2.54', git, True),
        ('tmux', ['tmux', '-V'], '3.2', _get('brew install tmux', 'sudo apt-get install -y tmux', 'tmux'), False),
    ]
    if 'claude' in agents:
        wanted.append(('Claude Code', ['claude', '--version'], CLAUDE_TRIED, 'claude update', True))
    result = []
    for name, command, least, fix, optional in wanted if window else wanted[2:]:
        version = re.search(r'\d+(\.\d+)+', run(*command).stdout) if services.program(command[0]) else None
        if name == 'pnpm' and (not version or int(version[0].split('.')[0]) < int(least)):
            fix = services.npm_install('pnpm')
        if not version:
            fix = 'curl -fsSL https://claude.ai/install.sh | bash' if name == 'Claude Code' else fix
            # A Git of any age installs the window; no Git at all does not.
            result.append((found(name, 'missing', f'bld needs {name} {least} or newer.', fix), False))
        elif [int(one) for one in version[0].split('.')] < [int(one) for one in least.split('.')]:
            asks = {'Git': 'Pi Durable agents ask for', 'Claude Code': 'bld was tried with'}.get(name, 'bld needs')
            result.append((found(name, 'old', f'This is {version[0]}; {asks} {least} or newer.', fix), optional))
        else:
            result.append((found(name, 'working', version[0]), True))
    brew = homebrew([one for one, _ in result])
    return [(brew, not homebrew([one for one, optional in result if not optional]))] * bool(brew) + result


# Tailscale

def cli():
    return 'tailscale' if services.program('tailscale') else TAILSCALE_APP


def typed(arguments):
    """A tailscale command that the person can paste. A Mac's app needs no sudo, and often no shell finds it by name."""
    name = 'tailscale' if shutil.which('tailscale') else services.program('tailscale') or TAILSCALE_APP
    return f'{"" if MAC else "sudo "}{shlex.quote(name)} {arguments}'


def tailscale(*arguments):
    """What it says, or {}. It answers from this computer itself, so one that needs more than five seconds hangs, and setup asks several times."""
    done = run(cli(), *arguments, limit=5)
    try:
        said = json.loads(done.stdout) if done.returncode == 0 else {}
    except (ValueError, RecursionError):
        said = {}
    return said if isinstance(said, dict) else {}


def silent(status):
    """Whether Tailscale does not answer or is off, so that nobody can tell whose devices there are."""
    return not status.get('Peer') and status.get('BackendState') != 'Running'


def _address(text):
    try:
        one = ipaddress.ip_address(text)
    except ValueError:
        return None
    return getattr(one, 'ipv4_mapped', None) or one


def plain(address):
    """An address in the one form that can be compared: the short one, and an IPv4 inside IPv6 as IPv4. A text that is none stays."""
    return str(_address(address) or address)


def device_addresses(device):
    """The valid, unscoped addresses Tailscale reported and whether any were malformed."""
    reported = device.get('TailscaleIPs')
    if not isinstance(reported, list):
        return [], reported is not None
    addresses = [str(address) for text in reported
                 if isinstance(text, str) and '%' not in text and (address := _address(text)) is not None]
    return addresses, len(addresses) != len(reported)


ADDRESS_UNKNOWN = 'Tailscale gave an address bld did not understand'


def own(status):
    """This computer's own addresses, or nothing. Without them nobody can tell whether a device is this computer, also when Tailscale answers otherwise."""
    me = status.get('Self')
    return set(device_addresses(me)[0]) if isinstance(me, dict) else set()


def here(devices, status):
    """Those of these devices that are this computer."""
    mine = own(status)
    return [plain(one) for one in devices if plain(one) in mine or _address(one) and (_address(one).is_loopback or _address(one).is_unspecified)]


def whole(devices, status):
    """These addresses with all others of the same devices, whoever owns them."""
    given = set(map(plain, devices))
    return given.union(*(there for one in (status.get('Peer') or {}).values() if given & (there := set(device_addresses(one)[0]))))


def login(status):
    user = (status.get('Self') or {}).get('UserID')
    # Before the first login Tailscale names both, without a value.
    return (status.get('User') or {}).get(str(user), {}).get('LoginName')


def my_devices(status):
    """The owner's other devices as [{'name', 'system', 'addresses'}]. Never this computer: every agent here has its address."""
    me = (status.get('Self') or {}).get('UserID')
    devices = []
    for one in (status.get('Peer') or {}).values():
        if one.get('UserID') != me or one.get('Tags'):
            continue
        addresses, malformed = device_addresses(one)
        name = one.get('DNSName', '').split('.')[0] or str(one.get('HostName'))
        devices.append({'name': name, 'system': str(one.get('OS')), 'addresses': addresses, 'malformed': malformed})
    return devices


def own_devices(status):
    """The same devices as [(name, addresses)], with phones and tablets first."""
    systems = {'ios': 'iPhone or iPad', 'android': 'Android', 'macos': 'Mac', 'windows': 'Windows', 'linux': 'Linux'}
    devices = []
    for one in sorted(my_devices(status), key=lambda one: one['system'].lower() not in ('ios', 'android')):
        system = systems.get(one['system'].lower())  # Text from Tailscale, so only the kinds known here are shown.
        name = f'{one["name"]} ({system or "kind unknown"})'
        if one['malformed']:
            name += f' ({ADDRESS_UNKNOWN})'
        devices.append((' '.join(store.shown(name).split()), one['addresses']))
    return devices


def _window(path, handler, port):
    return path == '/' and handler.get('Proxy') in (f'http://127.0.0.1:{port}', f'http://localhost:{port}')


def paths(serve, ports):
    """(address, path) of everything that leads to one of these ports. The owner can have put the window on another path too."""
    return [(name, path) for name, one in (serve.get('Web') or {}).items() for path, handler in (one.get('Handlers') or {}).items() if any(_window('/', handler, port) for port in ports)]


def off(name, path='/'):
    """Takes away this path only. Without it, Tailscale takes away everything at that number, also what is the owner's."""
    return f'serve --https={name.rpartition(":")[2]} --set-path={shlex.quote(path)} off'


def addresses(port, serve=None):
    """The private https addresses that lead to the window, and those that Tailscale would open to everybody. `serve` is what it said, when it was asked already."""
    serve = tailscale('serve', 'status', '--json') if serve is None else serve
    leads = [name for name, path in paths(serve, [port]) if path == '/']
    return leads, [name for name in leads if (serve.get('AllowFunnel') or {}).get(name)]


def old_names(leads, status):
    """The addresses that stand under a name this computer had before. Tailscale keeps them. Before its version 1.96.0 it can still answer under one until the certificate for that name runs out."""
    name = ((status.get('Self') or {}).get('DNSName') or '').rstrip('.').lower()
    return [one for one in leads if name and one.rpartition(':')[0].lower() != name]


def reset_takes(*ports, known=None):
    """`tailscale serve --https=PORT off` looks only under the present name, so an old one goes only with everything else. This says with what.
    Also with which addresses of the window, but for those `known`: named already, or with a number that is served again. None when the window goes too."""
    serve = tailscale('serve', 'status', '--json')
    others = sorted(serve.get('Services') or {})
    for part in [serve, *(serve.get('Foreground') or {}).values()]:
        web = part.get('Web') or {}
        others += [f'{name}{path} (to {handler.get("Proxy") or handler.get("Path") or "a text"})' for name, one in web.items()
                   for path, handler in (one.get('Handlers') or {}).items() if known is not None and not {name, name.rpartition(':')[2]} & known or not any(_window(path, handler, port) for port in ports)]
        others += [f'port {one}' for one in part.get('TCP') or {} if one not in {name.rpartition(':')[2] for name in web}]
    return 'Only a reset of tailscale serve takes that away. ' + (
        'It also takes away everything else that is served here, and that could not be read. Look first with: ' + typed('serve status') + '.' if not serve else
        f'It also takes away what else is served here, so set that up again afterwards: {store.shown(", ".join(others))}.' if others else 'Nothing else is served here.')


def https_ports():
    return [int(port) for port in tailscale('serve', 'status', '--json').get('TCP') or {}]


def private_address(settings):
    status = tailscale('status', '--json')
    if not status:
        return found('Tailscale', 'missing', 'Your phone reaches bld through Tailscale, and it is not installed or not started.',
                     'curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up' if not MAC else
                     'brew install --cask tailscale-app, then open it and log in' if services.program('brew') else
                     'Install the app from https://tailscale.com/download, open it and log in')
    if status.get('BackendState') != 'Running':
        return found('Tailscale', 'broken', 'Tailscale is not connected.', 'Open the Tailscale app and log in' if MAC else 'sudo tailscale up')
    if not status.get('CertDomains'):
        return found('Tailscale', 'broken', 'Private https is off in your Tailscale network, so the phone cannot open bld.',
                     'Switch on MagicDNS and HTTPS Certificates at https://login.tailscale.com/admin/dns')
    if not settings:
        return found('Tailscale', 'working', 'Connected, with private https.')
    port = settings['port']
    serve, prefs = tailscale('serve', 'status', '--json') or services.served(5), {} if MAC else tailscale('debug', 'prefs')
    leads, open_to_all = addresses(port, serve or {})
    https = settings['https']
    old = old_names(leads, status)
    public = [name for name in open_to_all if name not in old]
    if public:
        return found('private address', 'broken', 'Tailscale Funnel shows the window to the whole internet.',
                     # Served again without Funnel, the port stays and only the internet is shut out.
                     typed(f'serve --bg --https={public[0].rsplit(":", 1)[-1]} http://127.0.0.1:{port}'))
    # On a Mac the window serves the number again that it noted for itself.
    ours = set(re.findall(r'"port": (\d+)', json.dumps(ultimate._json(os.path.join(services.user_home(), '.ultimate/tailscale.json'))))) if MAC else {str(https)}
    again = '' if MAC else typed(f'serve --bg --https={https} http://127.0.0.1:{port}') + ' && '
    if open_to_all:
        return found('private address', 'broken', f'Tailscale Funnel is still on for an old name of this computer, {", ".join(open_to_all)}. So the window can be open to the whole internet. '
                     + reset_takes(port, known={*open_to_all, *ours}), f'{typed("serve reset")} && {again}bld service start')
    if prefs.get('OperatorUser'):
        return found('private address', 'broken', 'You are the operator of Tailscale here, so any program of yours could pose as your phone. '
                     'The window then stays closed.', typed('set --operator='))
    if serve is None or not MAC and not prefs:  # {} can mean that it does not say: `served` then gives None, and the prefs are never empty.
        unsaid, look = ('whether an address leads to the window. One can stand there, also one that is open to the whole internet', 'serve status') if serve is None else ('whether you are its operator here. If you are, any program of yours could pose as your phone', 'debug prefs')
        return found('private address', 'broken', f'Tailscale does not say {unsaid}.', f'Wait a minute, then run: bld check. If it stays, see what Tailscale says to: {typed(look)}')
    if not MAC:
        leads, old = ([name for name in names if name.endswith(f':{https}')] for names in (leads, old))
        if not leads and str(https) in (serve.get('TCP') or {}):
            kind = serve['TCP'][str(https)]
            there = [f'{name}{path} (to {handler.get("Proxy") or handler.get("Path") or "a text"})' for name, one in (serve.get('Web') or {}).items() if name.endswith(f':{https}')
                     for path, handler in (one.get('Handlers') or {}).items()] or [kind.get('TCPForward') or 'bld cannot tell what']
            return found('private address', 'broken', f'Something else has the private port {https} now: {store.shown(", ".join(there))}. The command takes all of that away. If you do not need it, run it, and then bld check again.',
                         typed(f'serve --{"tls-terminated-tcp" if kind.get("TerminateTLS") else "tcp" if "TCPForward" in kind else "https"}={https} off'))
    leads = [name for name in leads if name not in old]
    # The window refuses a port that also stands under another name.
    if old and not {name.rpartition(':')[2] for name in leads} - {name.rpartition(':')[2] for name in old}:
        at = old[0].rpartition(':')[2]
        return found('private address', 'broken', f'This computer has another name in Tailscale now, and the window still stands under the old one, {old[0]}. So no phone can open it. '
                     f'{reset_takes(port, known={old[0], *ours})} After the command, open https://{status["Self"]["DNSName"].rstrip(".")}{"" if at == "443" else ":" + at} on your phone and add the icon again'
                     + ('. Pair the phone again too, with: bld phone add.' if MAC else '.'), f'{typed("serve reset")} && {again}bld service start')
    if not leads and MAC and not services.screen():
        return found('private address', 'off', "The window makes it, after a login on the Mac's own screen.")
    if not leads:
        return found('private address', 'off', 'No private address leads to the window yet.',
                     'bld service start, then wait a minute' if MAC else typed(f'serve --bg --https={https} http://127.0.0.1:{port}'))
    return found('private address', 'working', f'https://{leads[0][:-4] if leads[0].endswith(":443") else leads[0]}')


# This computer

def power():
    """The Mac's sleep settings on mains power: {'sleep': minutes, 'disablesleep': 0 or 1}."""
    text = run('pmset', '-g', 'custom').stdout
    mains = re.search(r'AC Power:\n(.*?)(?:\n\S|\Z)', text, re.S)
    sleep = re.search(r'^\s+sleep\s+(\d+)', mains[1] if mains else '', re.M)
    lid = re.search(r'SleepDisabled\s+(\d)', run('pmset', '-g').stdout)
    return {'sleep': int(sleep[1]) if sleep else None, 'disablesleep': int(lid[1]) if lid else 0}


def computer(window=True):
    lanes = 'Lanes do not start again by themselves: open each with bld start NAME.'
    if not MAC:
        yes = services.lingers()
        user = os.environ.get('USER') or str(os.getuid())
        return [found('staying on', 'working' if yes else 'broken',
                      'bld runs while nobody is logged in.' if yes else 'bld stops when you log out, because lingering is off.',
                      None if yes else f'sudo loginctl enable-linger {user}'),
                found('after a restart', 'working', f'{"The window comes back by itself. " if yes else "The window comes back when you log in. "}{lanes}' if window else lanes)]
    now = power()
    awake = now['sleep'] == 0 or now['disablesleep']
    return [found('staying awake', 'working' if awake else 'broken',
                  'This Mac stays awake on mains power.' if awake else
                  f'This Mac sleeps after {now["sleep"]} minutes, and every lane stops with it. Keep it plugged in and its lid open. '
                  f'The old value comes back with: sudo pmset -c sleep {now["sleep"]}',
                  None if awake else 'sudo pmset -c sleep 0'),
            found('after a restart', 'working', lanes if not window else "The window comes back when you log in on the Mac's own screen, also after a macOS update "
                                                f'that restarted it. {lanes}')]


def used(port):
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(('127.0.0.1', port)) == 0


def projects(settings):
    places, result = ultimate.places(), []
    running = {one['folder']: one['port'] for one in places}
    # The launcher counts too: the check on each message looks at both processes.
    loaded = {one['folder']: ultimate.loader(one['pid']) or ultimate.loader(procs.parent(one['pid'])) for one in places}
    for project in settings['projects']:
        port, folder = project.get('port'), project['folder']
        name = os.path.basename(folder)
        if not os.path.isdir(folder):
            result.append(found(name, 'broken', f'Its folder is gone: {folder}', 'bld setup, and leave it out or name its new place'))
        elif not port:
            continue
        elif folder in running and ultimate.distrusted(folder):
            result.append(found(name, 'broken', 'You told the Pi Durable agent to distrust this project.',
                                'choose to trust the project in your Pi Durable agent, or run bld setup and leave it out'))
        elif loaded.get(folder):
            result.append(found(name, 'broken', f'The Pi Durable agent for {name} was started with {loaded[folder]}, so its messages are off.', 'Start it without.'))
        elif running.get(folder) == port:
            result.append(found(name, 'working', f'Its Pi Durable agent runs on port {port}.'))
        elif folder in running:
            result.append(found(name, 'broken', f'Its Pi Durable agent runs on port {running[folder]}, and bld looks for it on {port}.',
                                f'Stop that agent, then run: bld start {shlex.quote(name)} --agent ultimate {shlex.quote(folder)}'))
        elif lanes.starting(folder):
            result.append(found(name, 'off', 'Its Pi Durable agent is still starting.', 'Wait a minute, then run: bld check'))
        elif used(port):
            result.append(found(name, 'broken', f'Another program uses port {port}, which belongs to its Pi Durable agent.', 'bld setup. It offers a free port'))
        else:
            result.append(found(name, 'off', 'Its Pi Durable agent is not running.', f'bld start {shlex.quote(name)} --agent ultimate {shlex.quote(folder)}'))
    return result


# bld itself

def installed(log):
    wrong = [path for path, entry in log['paths'].items() if changes.fingerprint(path, entry['kind']) != entry['after']]
    # A starter skill that the person took away or replaced is no fault. One that leads nowhere is.
    optional = {path for path, entry in log['paths'].items() if entry['kind'] == 'link' and '/program/skills/' in entry['value']}
    wrong = [path for path in wrong if path not in optional] + [path for path in optional - set(wrong) if not os.path.exists(path)]
    lost = [path for path in wrong if not os.path.lexists(path) or not changes.kept(path, log['paths'][path])]
    if lost:
        return found('installation', 'broken', f'Something bld needs is gone from {", ".join(lost)}.', 'bld setup')
    return found('installation', 'working', f'Every file bld set up is in its place, under {store.home()}.')


def foreign(folders):
    """The window's server may run only its own release: whatever it loads can speak as the owner."""
    there = [os.path.join(folder, name) for folder in folders if os.path.isdir(folder) for name in os.listdir(folder)]
    if there:
        return found('window code', 'broken', f'This is not part of bld, and the window may load it: {", ".join(there)}.',
                     'Move it away, then run: bld service start')
    return found('window code', 'working', 'The window loads only its own release.')


def pairing(port):
    """On a Mac: whether the window asks for a paired device, and whether the phone's proof of pairing can reach another program."""
    missing = services.missing_gate()
    if missing:
        return [found('pairing', 'broken', f'The window does not ask for a paired device: its job does not set {" and ".join(missing)}.', 'bld setup')]
    paired = services.gated(port)
    if paired is False:
        return [found('pairing', 'broken', 'This window opens without a paired device. Its release is too old for this bld.',
                      'bld service stop. Then get the newest bld and run in its folder: ./bld setup')]
    serve = tailscale('serve', 'status', '--json')  # Asked once, so that the window's own address is never taken for another one.
    own = {int(name.rsplit(':', 1)[-1]) for name in addresses(port, serve)[0]}
    result = [found('pairing', 'working', 'The window opens only for a paired device. It says so itself.') if paired else
              found('pairing', 'broken' if services.running() else 'off', 'Not known: the window did not say whether it opens only for a paired device.',
                    'Wait a minute, then run: bld check' if services.running() else None)]
    for other, kind in (serve.get('TCP') or {}).items():
        flag = '--https' if kind.get('HTTPS') else '--tls-terminated-tcp' if kind.get('TerminateTLS') else None
        if flag and int(other) not in own:
            leads = [one['Proxy'] for name, web in (serve.get('Web') or {}).items() if name.endswith(f':{other}')
                     for one in (web.get('Handlers') or {}).values() if one.get('Proxy')] or ([kind['TCPForward']] if 'TCPForward' in kind else [])
            result.append(found('other address', 'note', f"Another program is served on port {other} of this computer's name{' (' + ', '.join(leads) + ')' if leads else ''}. "
                                'Your browser sends it the key that opens bld. Fine if you trust it as much as bld. If not, take that program\'s address away.',
                                typed(f'serve {flag}={other} off')))
    return result


def claude_hooks(answers):
    folder, program = answers.get('claude'), answers.get('claude_program')
    if not program or not os.path.exists(program):
        return found('Claude Code', 'broken', f'bld knows its lanes by the program {program or "claude"}, and that is gone.', 'Install Claude Code, then run: bld setup')
    if not folder or not os.path.lexists(os.path.join(folder, 'skills/bld')):
        return found('Claude Code', 'broken', f"bld's hooks are not in {folder or 'the settings folder of Claude Code'}, where it looks for your sessions.", 'bld setup')
    path = os.path.join(folder, 'settings.json')
    settings = changes.read_json(path)
    if settings.get('disableAllHooks'):
        return found('Claude Code', 'broken', 'All hooks are switched off, so no lane is seen and no message arrives.', f'Take "disableAllHooks" out of {path}')
    allowed = (settings.get('permissions') or {}).get('allow') or []
    if not set(messages.ALLOW) <= set(allowed):
        return found('Claude Code', 'off', 'The narrow allow rule is not set: a lane that replies or asks waits for your yes in its terminal.', 'bld setup, and say yes to the rule')
    return found('Claude Code', 'working', 'Lanes may send, read, reply and ask through bld.')


def errors():
    """The error log's last day. It holds times and kinds, never any text."""
    path = os.path.join(store.home(), 'errors.log')
    try:
        with open(path, encoding='utf-8') as log:
            lines = [line.strip() for line in log if line[:19] >= store.stamp(time.time() - 86400)[:19]]
    except FileNotFoundError:
        lines = []
    slow = [line for line in lines if line.endswith(' claude agents TimeoutExpired')]
    lines = [line for line in lines if line not in slow]
    if lines:
        return found('error log', 'broken', f'{len(lines)} in the last day, the last one: {lines[-1]}', f'Look at the times and places in: tail {path}')
    return found('error log', 'working', 'No error in the last day.' + (f' Claude Code was too slow to list its sessions (times: {len(slow)}).' if slow else ''))


def _day(when):
    """A moment as a person reads it. Today needs no date."""
    there, now = time.localtime(when), time.localtime()
    return time.strftime('%H:%M', there) if there[:3] == now[:3] else f'{there.tm_mday} {time.strftime("%b, %H:%M", there)}'


UNSAFE = "Nobody can come in here now: others may have read or changed bld's file main.json, or it is a link or a folder. Clear it first with: bld leave."


def main_computer():
    """On a computer that joined: who shows its lanes, and until when that one may answer."""
    if not os.path.lexists(os.path.join(store.home(), 'main.json')):
        if not os.path.lexists(os.path.join(store.home(), 'main.word')):  # `bld leave` takes both away. A join whose hour is over can leave this one.
            return [] if changes.is_set_up() else [
                found('main computer', 'off', f'bld cannot see who is let in here: it finds no setup of its own in {store.home()}.',
                      f'If that folder belongs on a disk, connect it. If it is closed, run: chmod 700 {shlex.quote(store.home())}. Then run bld check again. If bld was never set up here, or you took it away with bld undo, there is nothing to do')]
        return [found('main computer', 'off', f'bld cannot see who is let in here: main.json is not in {store.home()}, so nobody can come in now. Either a join ended without it, or the file is away, '
                      'and then its computer can come in again when it is back.', 'bld leave, if you want nobody to come in. Then that file lets nobody in either, should it come back. '
                      'To keep its computer, put the file back, or run on that one: bld computers add NAME, with the name of this computer')]
    from bldlib import far
    try:
        now = far.state()
    except store.Refused:
        return [found('main computer', 'broken', UNSAFE, 'bld leave. To let a computer in again after that, run on the one with the window: bld computers add NAME')]
    if not now and not far.surely_nobody():
        return [found('main computer', 'broken', f'bld cannot see who is let in here: main.json or main.word in {store.home()} is missing, damaged or closed. Nobody can come in now, but perhaps again when that is mended.',
                      'bld leave, if you want to shut the main computer out or do not know which one it is. That works also now. To keep it, run on that one: bld computers add NAME, with the name of this computer')]
    if not now:
        return [found('main computer', 'off', 'No computer is let in here. Only a file from before is left: a join whose hour is over, or one that was shut out.', 'To clear it, run: bld leave. If one was shut out on purpose, leave it so. If you want a computer in, run on the one with the window: bld computers add NAME')]
    name = store.shown(now['main'])
    if not now['joined']:
        return [found('main computer', 'off', f'{name} has not come in yet.', f'If a join here did not finish, paste its line again. Else look on {name}. If the hour of its code is over, run there: bld computers add NAME, with the name of this computer')]
    until = now['until'] or 0
    may = until > time.time()
    return [found('main computer', 'working' if may or not until else 'off', f'{name} shows the lanes of this computer since {_day(now["since"])}. ' + (
        f'It may answer here until {_day(until)}.' if may else 'It may look, but not answer.'), None if may else 'To let it answer for 30 days, run: bld join')]


def other_computers():
    """On the computer with the window: one line for each that joined, or shall. Each is asked now."""
    if not os.path.isdir(os.path.join(store.home(), 'computers')):
        return []
    from bldlib import computers
    result = []
    for one in computers.known():
        name = store.shown(one['name'])
        if one['state'] == 'waiting':
            result.append(found(name, 'off', 'It has not joined yet.', f'bld computers add {name}. It shows the line to paste there'))
            continue
        wrong, seen = computers.trouble(one['name']), f' Last seen {_day(one["seen"])}.' if one['seen'] else ''
        until = one['until'] or 0
        result.append(found(name, 'off', wrong + seen) if wrong else found(name, 'working', 'It answers. ' + (
            f'You may answer its lanes from here until {_day(until)}.' if until > time.time() else 'You may look at its lanes from here, but not answer. To change that, run there: bld join')))
    return result


UNCHECKED = 'The list of devices that may open the window could not be checked', 'It could not be checked whether '


def devices(settings):
    """What must never be on the list that the window goes by: this computer, or one whose lanes the window shows. And that the list could not be checked, which is no fault of the list."""
    from bldlib import setup
    listed = setup.window_devices()
    if listed is None:
        return [found('devices', 'broken', 'The settings of the window are gone, so bld cannot check which devices may open it.', 'bld setup')]
    if not listed:
        return []
    status, result, unsure = tailscale('status', '--json'), [], []
    leave, answer = 'bld setup, and leave that device out', 'so a program could answer in your name.'
    mine = here(listed, status)
    if mine:
        result.append(found('devices', 'broken', f'{", ".join(mine)} is this computer, and it is on the list of devices that may open the window. Agents run here, {answer}', leave))
    for name, more in setup.shown_here(settings).items():
        try:
            opens = setup.opens_bld(name, listed, status, more)
        except store.Refused:
            opens = unsure.append(name)
        if opens:
            result.append(found('devices', 'broken', f'{", ".join(opens)} is {store.shown(name)}, and it is on the list of devices that may open the window. Its lanes are in this window too: agents run there, {answer}',
                                f'{leave}. Or take the computer out: bld computers remove {store.shown(name)}'))
    if not own(status):
        result.append(found('devices', 'off', f'{UNCHECKED[0]}: Tailscale does not say which addresses this computer has.', 'Start Tailscale and sign in, then run: bld check'))
    elif unsure:
        result.append(found('devices', 'off', f'{UNCHECKED[1]}{store.shown(", ".join(unsure))} is on the list of devices that may open the window: ssh or Tailscale does not say where it is.',
                            f'ssh -G {store.shown(unsure[0])}. Correct what it says or start Tailscale, then run: bld check'))
    return result


def notebook():
    with store.notebook() as db:
        return [found(one['part'], one['state'], one['text'], one['fix']) for one in [*messages.health(db), *questions.health(db)]]


def everything(settings, log, closed):
    """All findings. `settings` is {} before setup."""
    from bldlib import setup
    if settings.get('only_joined'):
        return _only_joined(settings, log)
    agents = settings.get('agents', ['claude'])
    tools_found = [one for one, _ in tools(agents)]
    for one in tools_found:
        if not settings and one['part'] == 'Claude Code' and one['state'] == 'missing':  # Nobody has chosen yet.
            one.update(state='note', text='It is not installed. You need it only for Claude Code lanes.')
    private = private_address(settings)
    if tools_found[0]['part'] != 'Homebrew':
        tools_found = list(filter(None, [homebrew([private])])) + tools_found
    result = tools_found + [private] + computer()
    result.insert(len(tools_found), ultimate_there('ultimate' in agents))
    if settings and 'ultimate' in agents:
        result += filter(None, [git_name([one['folder'] for one in settings.get('projects', [])])])
    if not settings:
        for one in result:
            if one['part'] == 'staying on' and one['fix']:  # Setup does this itself.
                one.update(state='off', text=one['text'] + ' Setup switches it on.', fix='./bld setup')
        return result + [found('bld', 'off', 'bld is not set up on this computer.', './bld setup')] + _looked([('main computer', main_computer)])
    other = lanes.other_bld(os.environ.get('PATH', os.defpath))
    if other:
        result.append(found('command bld', 'broken', f'On your PATH, bld is another program: {other}. Your lanes would run that one, so they cannot ask or answer.',
                            'Take it away, or put ~/.local/bin before its folder on your PATH'))
    # The second: another computer shows the Claude Code lanes of this one. Only Claude Code has the switch for answers.
    switch = 'claude' in agents or settings.get('claude')
    looks = [('installation', lambda: installed(log)), ('window', lambda: services.state(settings['port'])), ('window code', lambda: foreign(closed)), ('projects', lambda: projects(settings)),
             ('main computer', main_computer), ('other computers', other_computers), ('devices', lambda: devices(settings)),
             ('Telemetry', lambda: telemetry.status(settings)),
             ('notebook', lambda: [one for one in notebook() if switch or one['part'] != 'answers']), ('error log', errors)]
    if switch:
        looks.insert(1, ('Claude Code', lambda: claude_hooks(settings)))
    if MAC:
        looks[-1:-1] = [('pairing', lambda: pairing(settings['port'])), ('phone', phone.state)]
    elif setup._let_in_now() == []:  # The window's own list. The saved answers can differ after something that broke off.
        result.append(found('phone', 'off', 'No device may open the window.', 'bld phone add'))
    return result + _looked(looks)


def _only_joined(settings, log):
    """A computer whose lanes another one shows. It has no window, so it needs no Node and no address."""
    result = [one for one, _ in tools(['claude'], window=False)] + computer(window=False)
    result += _looked([('installation', lambda: installed(log)), ('Claude Code', lambda: claude_hooks(settings)), ('terminals', lambda: services.terminals('bld join')),
                       ('main computer', main_computer), ('notebook', notebook), ('error log', errors)])
    return [{**one, 'fix': one['fix'] and one['fix'].replace('bld setup', 'bld join')} for one in result]


def _looked(looks):
    result = []
    for part, look in looks:
        try:
            one = look()
            result += one if isinstance(one, list) else [one]
        except store.Refused as error:
            result.append(found(part, 'broken', str(error), 'Do what the line says, then run: bld check'))
        except Exception as error:  # One broken part must not hide the others.
            store.note_error(f'check {part}', error)
            result.append(found(part, 'broken', f'It could not be looked at ({type(error).__name__}).', 'bld setup'))
    return result
