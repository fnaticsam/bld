"""What bld does when an agent calls one of its hooks: `bld hook claude EVENT`, with the event as JSON on standard input.

Every part names its own steps here. A step returns None or a dict for `hookSpecificOutput`. An error ends that step
quietly: the agent's terminal carries on and the error log gets one line without any text.
"""
import importlib
import json
import sys

from bldlib import store

STEPS = {
    'SessionStart': ('lanes.on_start', 'messages.on_start'),
    'UserPromptSubmit': ('lanes.on_busy', 'messages.on_prompt'),
    'PostToolUse': ('messages.on_tool',),
    'Stop': ('lanes.on_idle',),
    'SessionEnd': ('lanes.on_end',),
    'PermissionRequest': ('terminal.on_permission',),
    'Wait': ('messages.wait',),
}


def command_hook(arguments):
    provider, name = arguments
    if provider == 'codex' and name != 'PermissionRequest':
        return 0
    if name not in STEPS:
        print('bld: this is not one of the hooks bld knows.', file=sys.stderr)
        return 1  # Never 2: an agent would read that as "block this".
    try:
        event = json.loads(sys.stdin.read())
        if not isinstance(event, dict) or event.get('hook_event_name', name) != name:
            return 0
    except ValueError as error:
        store.note_error(f'hook {name}', error)
        return 0
    code, output = 0, {}
    for step in STEPS[name]:
        module, function = step.split('.')
        try:
            result = getattr(importlib.import_module('bldlib.' + module), function)(event, provider)
        except Exception as error:
            # After /resume this comes too early. The waiter beside this hook tries again, and reports it if that fails too.
            if event.get('source') != 'resume' or name != 'SessionStart' or getattr(error, 'code', None) != 'not_its_session':
                store.note_error(f'hook {step}', error)
            continue
        if isinstance(result, int):
            code = result
        elif result:
            output.update(result)
    if output:
        print(json.dumps({'hookSpecificOutput': {'hookEventName': event.get('hook_event_name', name), **output}}), flush=True)
        try:
            if provider == 'codex':
                importlib.import_module('bldlib.terminal').passed(event['_claimed'])
            else:
                importlib.import_module('bldlib.messages').arrived()  # Only now is a message counted as read.
        except Exception as error:
            store.note_error('hook arrived', error)
    return code
