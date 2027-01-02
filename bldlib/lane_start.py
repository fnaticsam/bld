"""Start in a setup folder, or find the exact process a previous tap started."""
import argparse
import os
import re
import sqlite3
import time

from bldlib import caller, changes, codex, lanes, owner, setup, store, terminal

AGENTS = ('claude', *lanes.READ_ONLY)
ENDED = store.Refused('ended', 'That start is no longer running. Check bld lanes, then start a new lane.')
CHANGED = store.Refused('changed', 'This start was for a different lane. Choose the project and agent again.')


def _projects(settings):
    projects = {}
    for number, item in enumerate(settings.get('projects', [])):
        folder = item['folder']
        name = os.path.basename(folder)
        reason = None
        if name in projects:
            reason = 'Two folders have this name. Choose just one in bld setup.'
        elif not lanes.NAME.fullmatch(name):
            reason = 'Use bld start in a terminal and give the lane a short name without spaces.'
        elif os.path.realpath(folder) != folder or not os.path.isdir(folder):
            reason = 'The folder moved or is now a link. Choose it again in bld setup.'
        projects[name] = (folder, setup.COLORS[number % len(setup.COLORS)], reason)
    return projects


def _existing(db, name, folder, agents):
    rows = [row for row in db.execute('SELECT * FROM lanes WHERE name = ?', (name,))
            if row['lasting'] or lanes.live(db, row['id'])]
    if not rows:
        return None
    row = rows[0]
    agent = lanes.agent_of(row)
    if len(rows) > 1 or row['folder'] != folder or agent not in agents:
        raise store.Refused('taken', 'Another lane owns this name. Run bld lanes, then use bld start with a different name in a terminal.')
    return row


def _process(db, lane, name):
    process = codex.running(db, lane)
    if process and not lanes._matching_pane(lanes._terminal(lane, name), process):
        raise lanes._no_terminal(process)
    return process


def _ready(db, lane, agent, pid):
    if agent in lanes.READ_ONLY:
        return codex.launched(pid)
    session = lanes.live(db, lane)
    origin = session and lanes._started_as(db, session['pid'])
    return origin and origin['id'] == lane


def _prompt(db, name, lane, agent):
    label = 'Claude Code' if agent == 'claude' else agent.title()
    return f'If {label} asks you to sign in or trust this folder, answer in its terminal with {lanes._to_open(db, name, lane)}.'


def _listed(db, actor, host, agents, projects):
    rows, waiting = [], {}
    for name, (folder, color, reason) in projects.items():
        row = dict(host=host, name=name, color=color, asks=True, reason=reason)
        rows.append(row)
        if reason:
            continue
        try:
            lane = _existing(db, name, folder, agents)
            if not lane:
                continue
            agent, identity = lanes.agent_of(lane), lane['id']
            process = _process(db, identity, name)
            if process and not _ready(db, identity, agent, process['pid']):
                row['reason'] = _prompt(db, name, identity, agent)
                waiting[identity] = (row, [process['pid'], process['started']])
            elif process or lanes.live(db, identity):
                row['open'] = identity
        except store.Refused as error:
            row['reason'] = str(error)
    unfinished = []
    directory = setup._in_home('lane-starts')
    if waiting and os.path.isdir(directory):
        store.private(directory, 'folder')
        for request in os.listdir(directory):
            if not re.fullmatch('[0-9a-f]{64}', request):
                continue
            saved = changes.read_json(os.path.join(directory, request))
            if saved.get('lane') not in waiting or saved['actor'] != actor or saved['host'] != host:
                continue
            row, process = waiting[saved['lane']]
            if saved.get('process') == process:
                unfinished.append(dict(request=request, host=host, name=row['name'], kind='project', agent=saved['agent'],
                                       state='starting', at=saved['at'], reason=row['reason']))
                del waiting[saved['lane']]
                if not waiting:
                    break
    return dict(result='list', creates=False, computers=[dict(id=host, name=host)], agents=agents,
                writes=terminal.answering(db), projects=rows, unfinished=unfinished)


def _refused(error):
    return dict(result='refused', code=error.code, reason=str(error), again=False)


def _request(db, verb, actor, host, request, projects, agents, given):
    directory = setup._in_home('lane-starts')
    os.makedirs(directory, mode=0o700, exist_ok=True)
    store.private(directory, 'folder')
    path = os.path.join(directory, request)
    saved = changes.read_json(path)
    if not saved and os.path.lexists(path):
        raise store.Refused('interrupted', 'This start could not be read. Check bld lanes before starting again.')
    if saved:
        if saved['actor'] != actor or saved['host'] != host or any(saved[key] != value for key, value in given.items()):
            raise CHANGED
        if 'refusal' in saved:
            return saved['refusal']
    elif verb == 'started':
        raise store.Refused('missing', 'No start was recorded. Check bld lanes before starting again.')
    wanted = saved or given
    name, agent = wanted['project'], wanted['agent']
    if agent not in agents or name not in projects:
        raise store.Refused('not_chosen', 'Choose this folder and agent in bld setup first.')
    folder, color, reason = projects[name]
    if reason:
        raise store.Refused('folder', reason)
    lane = lanes._lasting_id(db, agent, folder, name)
    if saved and (saved['folder'] != folder or saved['lane'] != lane):
        raise CHANGED
    if saved and not saved.get('process'):
        raise store.Refused('interrupted', 'The start was interrupted. Check bld lanes, then start a new lane.')

    def keep(**more):
        saved.update(more)
        if not changes.write(path, store.as_json(saved)):
            raise store.Refused('disk', 'Could not save this start. Check the disk and bld lanes.')

    def record(pid, started):
        keep(process=[pid, started])

    if not saved:
        saved = dict(actor=actor, host=host, lane=lane, folder=folder, at=store.stamp(time.time()), **given)
        keep()
        try:
            existing = _existing(db, name, folder, [agent])
            if existing and existing['id'] != lane:
                raise store.Refused('taken', 'A different lane uses this name. Open it from the lane list or close it first.')
            process = _process(db, lane, name)
            if process:
                record(process['pid'], process['started'])
            else:
                lanes._start(name, agent, folder, record=record)
        except store.Refused as error:
            if 'process' not in saved:
                keep(refusal=_refused(error))
            raise
    row = _existing(db, name, folder, [agent])
    if not row or row['id'] != lane:
        raise ENDED
    process = _process(db, lane, name)
    if not process or [process['pid'], process['started']] != saved['process']:
        raise ENDED
    prompt = _prompt(db, name, lane, agent)
    if not _ready(db, lane, agent, process['pid']):
        return dict(result='starting', step='open', reason=prompt)
    return dict(result='opened', lane=lane, project=dict(name=name, color=color),
                notes=prompt if agent in lanes.READ_ONLY else None)


def handle(verb, actor='', host='', request='', **given):
    try:
        if not caller.allowed() or not owner.ACTOR.fullmatch(actor):
            raise owner.FORBIDDEN
        with changes.alone(wait_for_start=True):
            settings = setup._answers()
            chosen = settings.get('agents')
            agents = [one for one in AGENTS if isinstance(chosen, list) and one in chosen]
            if settings.get('window_starts') is not True or not agents:
                if verb == 'list':
                    return dict(result='list', creates=False, agents=[], computers=[], projects=[], unfinished=[])
                raise store.Refused('disabled', 'Choose agents and allow phone starts in bld setup.')
            projects, here = _projects(settings), lanes._host_now()
            with store.notebook() as db:
                if verb == 'list' and not (host or request or given):
                    return _listed(db, actor, here, agents, projects)
                if host != here or not re.fullmatch('[0-9a-f]{64}', request):
                    raise owner.INVALID
                if not (verb == 'started' and not given or verb in ('start', 'started') and
                        set(given) == {'project', 'agent', 'kind'} and given['kind'] == 'project'):
                    raise owner.INVALID
                return _request(db, verb, actor, host, request, projects, agents, given)
    except store.Refused as error:
        if error.code == 'busy' and verb == 'started':
            return dict(result='starting', step='open', reason='Another bld command is running. Check again in a moment.')
        if error.code == 'busy' and verb == 'start':
            return dict(result='refused', code='busy', reason='Another bld command is running, so this did not start. Try again in a moment.', again=True)
        return _refused(error)
    except (OSError, sqlite3.Error, ValueError, KeyError):
        return _refused(store.Refused('unreadable', 'Could not check this start. Run bld lanes and bld check.'))


def window(arguments):
    parser = owner._Arguments(add_help=False, allow_abbrev=False, argument_default=argparse.SUPPRESS)
    parser.add_argument('verb', choices=('list', 'start', 'started'))
    for flag in ('actor', 'host', 'request', 'kind', 'project', 'agent'):
        parser.add_argument('--' + flag)
    try:
        reply = handle(**vars(parser.parse_args(arguments)))
    except store.Refused as error:
        reply = _refused(error)
    print(store.as_json(reply))
