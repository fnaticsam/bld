# How bld's parts fit together

One Python 3.9+ program, standard library only (a stock Mac has 3.9: no `match`, no `X | Y` types, no `removeprefix` on older). It runs on Linux and macOS. One notebook file, `bldlib/store.py`. No process of its own except the waiter that a Claude Code hook leaves behind.

## Rules for every part
- Plain, short code with few comments: a comment only where a reader would otherwise do harm. Every error a person sees says what to do next. Every command prints plain text for people, or JSON with `--json` for programs.
- bld never types into a terminal and never uses an agent's own message inbox to deliver.
- Nothing trusts a sender, session or lane named in an argument, except the receiver of a message. Who calls comes from the running process (`procs`, `lanes.current`).
- All changes happen inside `with store.write(db):`, and a claim is one such change. Bind to a process with pid and start time, never pid alone.
- Hooks never break the agent: `hook.py` catches errors and logs one line without text.
- Message text, questions and answers never go to a log, an argument list of another program, or an error text.
- `BLD_HOME` names another folder than `~/.bld`. Tests always set it.

## Who owns which file
| File | Part | Owner |
|---|---|---|
| `bld`, `bldlib/store.py`, `bldlib/hook.py`, `CONTRACT.md` | shared base | the integrator; ask for changes in your report, or make the smallest one and say so |
| `bldlib/procs.py`, `bldlib/lanes.py` | processes, lanes, start, feed | lanes |
| `bldlib/messages.py`, `bldlib/labels.py`, `plugins/claude/` | messages and delivery to Claude Code, warnings | messages |
| `bldlib/ultimate.py`, `addons/ultimate/` | messages for bld's built-in Pi Durable lanes | ultimate |
| `bldlib/questions.py`, `compat/lane-question` | questions agents ask with `bld ask`, answers from the window | questions |
| `bldlib/owner.py`, `bldlib/terminal.py`, `bldlib/caller.py`, `compat/lane-message` | the owner's own messages, forwards, terminal questions, permissions, who may answer | owner |
| `bldlib/setup.py`, `bldlib/services.py`, `docs/` | setup, check, undo, services, power, help page | setup |
| `bldlib/phone.py` | pairing a phone on a Mac | pairing |
| `bldlib/page.py`, `page/` | setup's page in the browser | page |
| `bldlib/seal.py`, `bldlib/far.py`, `bldlib/chat.py`, and `who()` in `bldlib/caller.py` | what another computer may ask here | the other side |
| `bldlib/computers.py`, `compat/lane-chat`, and one hook each in `lanes.py`, `questions.py`, `owner.py` | asking the other computers | main's side |

## What the parts offer each other
Names, arguments and results are fixed. Until a part is there, build against this list with a tiny stand-in of your own that you do not commit.

`procs` (Linux and macOS): `parent(pid) -> int|None`, `born(pid) -> str|None` (start time that tells a reused pid apart, stable in every language), `arguments(pid) -> list[str]|None`, `folder(pid) -> str|None`, `session(pid) -> int|None` (the Unix session), `ancestors(pid=None) -> list[int]` (nearest first), `alive(pid, started) -> bool`.

`lanes`:
- `current(db) -> Row|None`: the live session row the calling process belongs to, found by walking up its parents to a registered pid with the same start time. `CLAUDE_CODE_SESSION_ID`, when set, must agree, else None.
- Codex uses only `starts`. Its descendants cannot register or use `current`. A running local lane has `pid`, `socket` and tmux `session` in the feed. A matched chat adds equal `session_id` and `thread_id`. The newest locked rollout wins. No match means `unknown`.
- Gemini uses the same process and mailbox rules. In format 1 a Codex row with port -1 means Gemini. Use `lanes.agent_of(row)` for the agent name. Only local feeds include `agent: "gemini"`. A verified hook and recording add `session_id` and absolute `chat_file` together. The window must check both again and never search for a chat.
- `find(db, name, *, message=False) -> Row`: an exact id wins unless `message=True`, when a name matching another lane's id requires a choice using `id:<lane id>`. Refuses `no_lane` and `several_lanes` (and lists them).
- `live(db, lane_id) -> Row|None`: its running session, newest first, checked with `procs.alive`.
- `label(row) -> str`: the short name to show.
- `register(db, provider, session_id, pid, folder, name=None, transcript=None, tmux=None, port=None) -> lane id`.
- `feed(db) -> dict`: the lane list for the window. Only the local lane list includes the project's folder as `repo`.
- hook steps `on_start`, `on_busy`, `on_idle`, `on_end`.
- `bld lanes --json` prints a bare list: `[{'id', 'name', 'agent', 'state', 'folder', 'lasting', 'port', 'stuck'}]`, and `'session_id', 'pid'` for a session whose process is known and still the registered one (`feed` has both too). The window opens a Claude chat only when `pid` and `session_id` both match Claude's own record and that process still has the start time in the record. `messages --json` and `health --json` print an object with `"v": 1`. The window reads all three, so a change of form needs a change there first.

`messages`:
- Messages still waiting (`waiting` or `woken`) follow the chat named in `to_session`. Those without one stay with the lane. A reply goes to the lane that wrote unless the chat that wrote is still running in another lane. Then the reply goes to that chat in its new lane.
- `save(db, sender, text, to_lane, to_session=None, type='note', reply_to=None, needs_reply=False, from_lane=None, from_session=None, item=None, source=None, note=None, repeat_key=None) -> id`, inside the caller's `write`. `source` is `{'lane','session','writer'}` for a forward. It checks length, limits and whether the message can wait. The same `repeat_key` returns the first id.
- `wake(db, message_id) -> dict` after the commit: `{'state', 'reason'}`. For Claude Code it does nothing but look (the waiter sees the notebook within a second); for Pi Durable it calls `ultimate.wake(db, message_id)`.
- `take(db, session_row, route) -> str|None`: claims everything waiting for this session that fits and returns the finished text. Used by the hooks and `read`. For Pi Durable lanes nothing is claimed: `ultimate.collect` returns each unread message until `taken` records it.
- `stuck(db, lane_row) -> dict|None`: `{'since', 'reason', 'fix'}` for a lane that takes no messages. Reasons: `not_delivered`, `lane_closed`, `no_turn`, `not_listening`, `paused`, `limit`. The lane list adds one of its own, `without_bld`: a session that started before bld was set up, or without its hooks.
- `rows(db, before=None, limit=200) -> list[dict]` for `messages --json`; `health(db) -> list[dict]` with `{'part', 'state': 'working|off|broken', 'text', 'fix'}`.
- hook steps `on_start`, `on_prompt`, `on_tool`, `wait`. The trial showed: a hook with `asyncRewake` that exits with 2 wakes an idle session from a plugin, the wake runs the prompt hook, and that hook brings the text. So the waiter's notice is fixed and holds no message text.

`labels`: `finished(row, lane_name, asked=None) -> str`: header and label by `sender`, every line quoted, hidden characters shown as marks. `LIMIT = 9900` UTF-16 units for hook output and ordinary messages. An owner answer over that limit stays queued for `bld read`. The hook gives a notice and can deliver later messages. Where a long message leaves no room for the notice, the notice comes at the next hook with room for it.

`questions`: `cards(db) -> list`, `answer(db, item_id, revision, key, choices, words, actor) -> dict`, `open_items(db, session) -> list`. An answer is stored once and goes to the session that asked as an `owner_answer` message. bld accepts up to 8,000 characters per comment and 16 KiB of UTF-8 across the comments, with a limit of 65,536 UTF-16 units for the rendered message. The window counts the whole answer, including its questions, chosen labels and comments, against its 16 KiB limit, so it stops before bld does.

A question card names the lane in `lane_id` and the chat in `session_id`. A card sent to another computer leaves out `session_id` if the chat has ended. When the chat moves, the open question's revision changes. An approval counts only in the lane the owner saw.

`owner`: `tell(db, session, text, actor, key, source=None, note=None) -> dict`.
`caller`: `allowed() -> bool`: whether this call comes from bld's own window server, started by bld's own service. Asked before anything that stores an owner's words.
`ultimate`: `wake(db, message_id) -> dict`, `places() -> list` (running Pi Durable projects in the account's own `~/.ultimate`, with port and folder), `state(port) -> 'idle'|'busy'|'paused'|None`.
`phone`: `state() -> dict` for `check`; `allowed(cookie) -> str|None` is asked by the window through `bld phone verify` on standard input.

## Several computers
"Main" has the window. An "other" computer joins it. Main asks by ssh, and each request to `bld far` carries a seal made with the key that both share. Names in examples: main is `studio-mac`, the other is `garden-box`.

`seal` (both sides use the same one):
- `make(key, do, args, text, at) -> bytes`: the whole request for standard input: the seal, a line break, the body.
- `opened(key, data) -> dict`: the request, or Refused `forbidden` or `clock`. The seal is compared over the bytes as they came, before anything is read as JSON.
- `once(seal)`: notes a seal that counts only once, or Refused `repeated` or `storage`. The note comes before the look at main's permission.
- `joined(code, body) -> str`: the hex that proves, in the answer to `join`, that the other one knows the code.

`caller`: `who() -> 'window'|'main'|None`; `allowed()` is `who() == 'window'`, so every door is shut for main until it asks `who() is not None` by name. Those are `owner._send` without a forward, `owner.tell`, `terminal.answer`, `terminal.cards` and `questions.answer`. `'main'` is said only inside the process of `bld far`, only after the seal was right, and only while the owner's yes on that computer counts. The check for the window stays as strict as it is.

`far` (on the other computer):
- `command_far([])`: serves one request from standard input and ends. The order is fixed: seal, time, table, note, permission, work. It never asks another computer.
- What it prints: a line `bld1`, then one JSON object: `{"said": X}`, or `{"refused": CODE}` with `forbidden`, `clock` (also `"now"`: the time there in whole seconds), `invalid_request`, `other_version`, `repeated`, `storage`, `not_allowed` (the owner's yes is missing or over), `stuck` (a request that hangs holds the lock), `unsafe_folder` or `unavailable`. After `unavailable` a `send` or `answer` may have happened. X is what the window's own entry prints, with its own refusals.
- `args` are the words that the window uses: `cards` and `terminal` `["cards"]`, `picture` `["picture"]`, `answer` `["answer"]`, `look` `["state", QID]`, `["admission", ACTOR, KEY]`, `["answered"]` or `["status", "--key", KEY]`, `send` `["send", "--actor", A, "--lane", L, "--session", S, "--key", K]` and perhaps `"--prompt"` or `"--permission"`, ID, `"--revision"`, R, in this order. The others have none. Ids are those of that computer.
- `join` is sealed with the code, and its `text` is the new key as 64 hex characters: `{"joined": seal.joined(code, body)}`, body being everything after the first line break. `bye`: `{"bye": true}`. `hello`: `{"v": 1, "system": "mac"|"linux", "until"}`.
- `list` is `lanes.feed` without the local place's `repo` folder, and beside it `ultimates: [{"id", "name", "state"}]`. A state can be `unknown`. A v1 list with `codex` in `text` includes Codex only after consent on the joined computer. `chat` has JSON in `text` with `session` for Claude or `codex` (local lane ID) and `thread` (live UUID) for Codex, and perhaps `before`, `length`, `after`, `identity`; its answer has the window's form, with `state` `read`, `empty`, `missing` or `none`.
- Without the owner's yes each question that could be answered has the delivery `terminal` and `"terminal_only": "not_allowed"`, also in `look state`. A permission request keeps its tool, folder and fields and has `"terminal_only": "not_allowed"`, or the reason that it has anyway. Claude Code's own questions stand in `in_terminal` with `"terminal_only": "not_allowed"` and without their text.
- `may(do, args) -> bool`: the only place that decides what main's permission covers. Everything, while the end date counts.
- One computer is let in at a time. A join first calls `expect(main)`: it does all that `forget()` does, with the same results, and notes that a join runs, which lets nobody in yet. Its very last step is `permit(until, main, code)`: in one write `main` may come in with the code for an hour, and answer until `until`, or only look when that is None. Refused `no_main` when `forget()` or another join ran since `expect`. If the new one never comes in, nobody is let in.
- `permit(until, main)`: a new end for the one that is let in; refused when that is another one or nobody. `permit(None)` takes the yes away. `forget()`: main is out at once; its file and the notes are gone. After `forget()` and `permit(None)` nothing of main's is stored any more, and what no agent has got yet is taken back; False when the notebook was busy or damaged, so that this last part did not happen: call it again. Refused although main is out: `storage` when the notes cannot be cleared, `unsafe_folder` when the notebook is open to others. `forget()` needs no lock, so a request that hangs does not hold it up. `expect` and `permit` are refused `stuck` after 5 s then, and after `expect` the one before is out all the same. Each text says who is let in at that moment.
- `main.word` holds a random word, and only an entry of `main.json` with the same word counts. `expect` writes a new one before it asks for the lock, and `forget()` deletes it. So nothing that is written back later lets anybody in, and of two joins the later one counts. `permit` tells joins apart by name only, so two at once for the same name need setup's own lock.
- A `main.json` that is open to others, a link or a folder lets nobody in: `state()` and each request are refused `unsafe_folder`, with the fix. A damaged one lets nobody in either: `state()` is None and each request is refused.
- `state() -> {'main', 'since', 'joined', 'until'}|None`. `until` is the end of the owner's yes, not of the code.

`computers` (on main):
- `fit(name)`: None, or Refused `bad_name` with the `Host` lines to add. The name for ssh is the name on screen; bld never gives another.
- `known() -> [{'name', 'state', 'seen', 'until'}]`: `state` is `waiting`, `in`, `off` or `old`. Never a key. `off` is a word for programs only: a person reads that the computer does not answer.
- `invite(name) -> {'name', 'line', 'until'}`: a new code and the line to paste there, which gets bld (`setup.PROGRAM_SOURCE`) and joins. `finish(name) -> bool`: whether it has joined. `trouble(name) -> str|None`: tries ssh and says what is wrong. `remove(name) -> list[str]`: what the person should read.
- `feed(own)`, `cards(own)`, `terminal(own)`: this computer's own answer in, the joined one out. While no computer has joined, the same bytes as before.
- `route(id) -> (name|None, id there)`. `note(key, name)`: before anything is sent; when it cannot be written, nothing is sent. `holder(key) -> name|None`.

`setup`: `command_join`, `command_leave`; `Finder.computers() -> [{'id', 'name', 'system'}]`; `checked(...)` with `fleet` in the answers can refuse with `agents_there` or `bad_name`. `computers` has `command_computers`.

`compat/lane-chat NAME ARGUMENT`: the chat of a lane there, in the form the window reads today, or exit code 255.

**The ssh connection.** The options of the plan, with `GSSAPIDelegateCredentials=no` as well. A connection that is kept has a short name that carries the asked name: the first 8 characters of the hash of that name, `-%C`, in the folder `s` of bld's folder (`~/.bld/s/`). Its full length may be 103 bytes on a Mac and 107 on Linux. When it does not fit, the call uses a plain connection: `ControlMaster=no`, `ControlPath=none`.

**Words.** A computer that cannot be reached "does not answer" on a card and gives "no answer" in a list. Never "off": bld cannot know that.

**Reading a second time.** When a card's session is missing in that computer's list, main reads the list once more: once, only that computer, within the same time limit.

**The question at `bld join`.** Whether main may answer is asked every time. When answers were off on a computer with a bld of its own, it also says, word for word: "This also switches answers on for the phone of this computer's own bld." After a no the switch stays as it was. This has a test.

## Files the window calls
Three small entry files, regular files owned by the user that nobody else can write: `compat/lane-list`, `compat/lane-question` and `compat/lane-message`. The window passes `BLD_HOME` on to them when it has one. They speak exactly what the window reads today (its own code is the contract: `extensions/cockpit-inbox/ledger.ts`, `extensions/cockpit-inbox/answer.ts`, `extensions/cockpit-lane/terminal.ts`, `extensions/cockpit/feed.ts`), so the window needs no change for them. Each only imports `bldlib` from the folder above it.

`lane-list` gives another computer whose last request failed `hosts[NAME].why`: `silent`, `closed`, `unknown_key`, `no_login`, `no_bld`, `shut_out`, `other_version`, `clock`, `too_much`, `storage`, `unsafe_folder`, `stuck`, `invalid_request` or `wrong`. An unknown word reads as if there were none: it does not answer. What the other computer says there has no seal, so it is good for a sentence and gives nobody a right. A computer that is `wrong` keeps its row, without lanes, also while a new line for it waits, until it has joined.

`lane-message close --key KEY --actor ACTOR` and `lane-question close-key ACTOR KEY` are the last look of the window at a key. They only report what is recorded, exactly as `status` and `admission` do, also for a key that went to another computer. They close nothing, so `closed` is in no answer.

A key that goes to another computer is written into the notebook of main first (table `sent_on`, forced to the disk, never deleted), then into its note in `computers/keys`, and only then it goes out. When the notebook has the key and its note is gone or damaged, no look says that nothing arrived: `status` has no `id`, `admission` gives the error `unavailable`. A second try with the same key adds the key with a `+`, so that a first try that fails later in another tab does not say that nothing was sent. When the notebook is held for more than 5 s, nothing goes out: `busy`. What this cannot know: a key that was sent before the update and lost its note, and what was sent after the copy when an older copy of the notebook is put back.

What the window says for each. `shut_out` and `wrong` count at once, `silent` only once the computer is in `stale`:
- `silent`: garden-box does not answer. It may be asleep or not in your network.
- `closed`: garden-box takes no ssh. Switch it on there.
- `unknown_key`: ssh does not know garden-box yet, or another key came than before. If you have never used it from the main computer, run there `ssh garden-box` and compare the key it shows with the one on garden-box. If it worked before, find out first why the key is another one: garden-box was set up anew, or another computer answers.
- `no_login`: ssh was not let in to garden-box. On the main computer, try: ssh garden-box
- `no_bld`: bld did not start on garden-box. Run there: bld check
- `shut_out`: garden-box does not let this window in any more: it was shut out there, or garden-box was set up anew. If that was on purpose, leave it so. If you want it back, run `bld computers add garden-box` on the main computer, paste the line at garden-box itself and say yes there.
- `other_version`: garden-box needs a newer bld. Run there, in bld's folder: git pull && ./bld join
- `clock`: The clock on garden-box is wrong. Set it right there.
- `too_much`: garden-box answers with more than this window can show. Look on garden-box itself.
- `storage`: garden-box cannot write in bld's folder. Look there whether its disk is full.
- `unsafe_folder`: bld's folder on garden-box is open to others. Run there: bld check
- `stuck`: An earlier request hangs on garden-box. Restart it.
- `invalid_request`: garden-box did not understand this bld. Update bld on both computers.
- `wrong`: Another computer answers under the name garden-box: it did not know the code of your line. So this window asks it nothing. Look first where that name leads, in the ssh settings of the main computer and in your network. Only when it leads to the right computer again: `bld computers add garden-box` on the main computer, and paste the line at garden-box itself, not over ssh.
