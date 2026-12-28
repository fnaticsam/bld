"""What the system knows about a running process, on Linux and macOS. Every answer is None once the process is gone.

`arguments`, `variable`, `program` and `folder` are also None on a Mac for a process of another user.
"""
import ctypes
import os
import subprocess
import sys

MAC = sys.platform == 'darwin'
# What an agent sets for its shell. It goes along into a terminal that the agent opens, where its process no longer stands above.
AGENT_MARKS = 'CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'CODEX_SANDBOX', 'ULTIMATE_SUPERVISED', 'ULTIMATE_INSTANCE_OWNER'


def _stat(pid, sure=False):
    """The fields of /proc/PID/stat from the state on. The program name before them can hold spaces and brackets.
    A /proc with hidepid=1 hides the processes of others. They count as gone, or with `sure` as an error."""
    try:
        with open(f'/proc/{pid}/stat', 'rb') as file:
            fields = file.read().rpartition(b')')[2].split()
    except (FileNotFoundError, ProcessLookupError):  # Any other error does not say that the process is gone.
        return None
    except PermissionError:
        if sure:
            raise
        return None
    return None if not fields or fields[0] in (b'Z', b'X') else fields


def _ps(pid, column):
    # The language and time zone of the caller would change how the start time is written.
    found = subprocess.run(['/bin/ps', '-o', 'stat=', '-o', column + '=', '-p', str(pid)],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, env={'LC_ALL': 'C', 'TZ': 'UTC'})
    if found.returncode not in (0, 1):  # 1: there is no such process.
        raise OSError('ps gave no answer')
    state, _, value = found.stdout.strip().partition(' ')
    return None if not value or state.startswith('Z') else ' '.join(value.split())


def parent(pid):
    if MAC:
        found = _ps(pid, 'ppid')
    else:
        fields = _stat(pid)
        found = fields and fields[1]
    return int(found or 0) or None


def born(pid, sure=False):
    """When it started, as a text to compare: a reused pid has another one. On Linux it holds the boot as well."""
    if MAC:
        return _ps(pid, 'lstart')
    fields = _stat(pid, sure)
    if fields is None:
        return None
    with open('/proc/sys/kernel/random/boot_id') as file:
        return f'{file.read(8)}-{int(fields[19])}'


def alive(pid, started):
    return started is not None and born(pid) == started


def session(pid):
    try:
        return os.getsid(pid)
    except OSError:
        return None


def ancestors(pid=None):
    found = []
    above = parent(pid or os.getpid())
    while above:
        found.append(above)
        above = parent(above)
    return found


def every():
    """[(pid, parent, command line)] of all that runs."""
    found = subprocess.run(['/bin/ps', '-A', '-ww', '-o', 'pid=', '-o', 'ppid=', '-o', 'command='], stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', errors='replace')
    return [(int(pid), int(above), command) for pid, above, command in (line.split(None, 2) for line in found.stdout.splitlines() if len(line.split(None, 2)) == 3)]


def program(pid):
    """The file that runs, whatever its first argument says."""
    if MAC:
        buffer = ctypes.create_string_buffer(4096)
        return os.fsdecode(buffer.value) if ctypes.CDLL(None).proc_pidpath(pid, buffer, 4096) > 0 else None
    try:
        return os.readlink(f'/proc/{pid}/exe')
    except OSError:
        return None


def calls_itself(pid):
    """Its short name, also of a program that cannot be read. Any program can choose it, so it proves nothing."""
    return os.path.basename(_ps(pid, 'comm') or '')


def arguments(pid):
    if MAC:
        words = _mac_words(pid)
        return [os.fsdecode(one) for one in words[0]] if words else None
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as file:
            found = file.read()
    except OSError:
        return None
    return [os.fsdecode(one) for one in found.split(b'\0')[:-1]] or None


def environment(pid):
    """The variables the process was started with, as "NAME=value" texts. A Mac hides them for its own protected programs."""
    if MAC:
        words = _mac_words(pid)
        found = words[1] if words else []
    else:
        try:
            with open(f'/proc/{pid}/environ', 'rb') as file:
                found = file.read().split(b'\0')
        except OSError:
            return None
    return [os.fsdecode(one) for one in found if b'=' in one] or None


def variable(pid, name):
    """One variable of the environment that the process itself was started with."""
    return next((one[len(name) + 1:] for one in environment(pid) or () if one.startswith(name + '=')), None)


def _mac_words(pid):
    """(arguments, environment) as the process got them."""
    # `ps` joins the arguments with spaces, so it cannot tell one with a space from two.
    system = ctypes.CDLL(None)
    question = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
    size = ctypes.c_size_t(1 << 20)
    buffer = ctypes.create_string_buffer(size.value)
    if system.sysctl(question, 3, buffer, ctypes.byref(size), None, 0) or size.value <= 4:
        return None
    count = int.from_bytes(buffer.raw[:4], sys.byteorder)
    _, _, rest = buffer.raw[4:size.value].partition(b'\0')  # after the path of the program
    words = rest.lstrip(b'\0').split(b'\0')
    return words[:count], words[count:]


def folder(pid):
    if MAC:
        # proc_pidinfo with PROC_PIDVNODEPATHINFO: the folder's path is 1024 bytes, after 152 bytes about the folder itself.
        buffer = ctypes.create_string_buffer(2352)
        if ctypes.CDLL(None).proc_pidinfo(pid, 9, ctypes.c_uint64(0), buffer, 2352) != 2352:
            return None
        return os.fsdecode(buffer.raw[152:1176].partition(b'\0')[0]) or None
    try:
        return os.readlink(f'/proc/{pid}/cwd')
    except OSError:
        return None


def above():
    """{pid: arguments} of each process above this command, up to the system's first one. An error when the chain breaks off or one cannot be read: an agent could be there."""
    found = {pid: arguments(pid) for pid in ancestors()}
    if 1 not in found:
        raise OSError('the processes above this one do not lead to the first one')
    for pid, words in found.items():  # The first may be hidden. A Mac does not let us look into its login programs, which run as another user.
        if not any(words or ()) and not (pid == 1 and words is None) and not (MAC and _ps(pid, 'uid') not in (None, str(os.getuid()))):
            raise OSError(f'process {pid} cannot be read')
    return {pid: words or [''] for pid, words in found.items()}


def at_a_terminal():
    """Whether this command itself reads from and writes to one, without the mark of an agent. Closed input or output is none."""
    try:
        return all(one is not None and one.isatty() for one in (sys.stdin, sys.stdout)) and not any(name in os.environ for name in AGENT_MARKS)
    except ValueError:
        return False
