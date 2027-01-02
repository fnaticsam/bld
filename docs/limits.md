# What bld changes and who it trusts

## Setup and removal

- **Files.** The program uses Python’s standard library. It stores its code and data in `~/.bld` by default. Setup shows each file it changes elsewhere and backs up existing files.
- **Temporary names.** A file beside your settings with `.bld-new-` and a random suffix after its name may be the original, still as open as it was. It may hold the only copy of your edit. Look inside before you delete it. An edit in the last instant before the swap can still be lost. The same goes for an edit saved while setup undoes its first steps after a failure, and for the window’s own settings file while setup writes it. Numbers with very many digits in that file can be rounded.
- **Undo.** Run `bld undo` in your own terminal. It restores unchanged files byte for byte. If you edited settings after setup, it removes only what bld added. It can then leave a settings file that you must look at yourself. The window’s files stay in `~/.bld` until you delete them. While undo runs, `bld start` refuses. Try again when undo is done. If you edited a whole file that bld created, [check what undo leaves in place](help.md#setup-and-undo).
- **Files of other users.** If a settings file in a shared folder belongs to another user, setup or undo can replace it with a file of yours.
- **Access lists on a Mac.** Setup and `bld join` refuse to add to or change a Claude Code or project settings file that has its own access list. They do not check when they only take out what bld added, and `bld undo` never checks. The list is then lost, and other people may be able to open the file.
- **Sessions.** Undo ends sessions in bld’s terminals. If you open another pane in a lane’s terminal while undo runs, that pane ends too. It asks before deleting its database of messages and questions and the window’s own chats. See [removal instructions](start.md#taking-it-away).
- **Codex.** Close all Codex lanes and uncheck Codex in `bld setup` before going back to bld 0.3.5 or earlier because those versions cannot stop programs under Codex from gaining lane rights. A program that detaches itself from Codex can bypass the block on lane messages and questions. On a Mac, a command that Codex was running can go on after `bld close`. Even when Codex works, bld can show `unknown` if the last 8 MiB of chat contain no complete turn marker, the sessions tree has more than 50,000 entries, or discovery takes longer than one second across all Codex lanes.
- **Codex permissions.** Only a lane started by bld on the computer with the window can ask your phone. Helpers, joined computers, requests the phone would hide or shorten, and chats bld cannot match stay in the terminal. Codex cannot send messages or use `bld ask`.
- **One place at a time.** Codex waits before it opens its prompt. A key or click in the focused terminal in the last minute keeps the request there. With no terminal attached, the phone can answer. A key, an attachment, the switch ending, the window going quiet for 150 seconds or nine minutes of waiting hands the request to the terminal. Codex may show only a short hook status while it waits. If you see nothing, press any key. A phone answer covers one call. “Passed to Codex” tells you bld sent the answer. Another hook or Codex can still stop the call.
- **Gemini CLI.** Close it in a terminal on its own computer. A joined computer can share the current chat up to 8 MiB, but takes no messages. Read larger chats in Gemini. Questions, permission answers and subagent chats are unavailable for Gemini. Messages give no approval, and Gemini cannot use `bld verify`. When a message arrives at the end of a turn, Gemini’s terminal calls it “Agent execution blocked” and may say that the request failed. The message arrived all the same. Close Gemini lanes and uncheck Gemini before going back to 0.3.9. That version reads the notebook but treats those lanes as Codex.
- **Gemini state.** Hooks receive event text but bld saves no prompts or answers. It checks the process and the chat file’s first record. A missing or mismatched chat gives `unknown`. After `/clear` or `/resume`, a new chat may appear only on the next turn. `waiting` means Gemini asked for permission in its terminal. It can last until the tool finishes or the turn ends. If a hook is missed, the last state and chat stay until the next one.
- **Agent access.** An agent started inside a session, as the same user, can act as that session: it can read its messages and verify its approvals. An agent can open its own terminal and run `bld undo`. It gains no extra rights, but you lose bld until you run setup again.

## Telemetry

Telemetry is off unless you choose it. It reads local Claude Code and Codex chats, plus Gemini chats if selected in setup, and project folders to count tokens, lines of code and finished changes. It does not count work on other computers, in the cloud or on the web. A computer that only joined another one has no Telemetry.

Gemini counts include subagents and rewound messages. Cached tokens are part of input. Tool prompts add to input and thoughts add to output.

At the start of each run, even after a long break, Telemetry removes old counts. It keeps whole hours of token counts and a one-way hash of each call for up to 8 days, and commits and their counts for up to 35 days. A previous summary can stand in for less than a day. It also keeps project names, times and positions in files so it can continue counting. It saves no chat text and no commit titles. Nothing is sent away, also not to us. Every device you let into the window can see the counts and project names.

A run looks at up to 50,000 directory entries and reads the newest 10,000 chat files it finds. It reads up to 16 MiB at a time and parses usage lines up to 256 KiB. It keeps up to 200,000 calls and 20,000 commits. Skipped counts include unfinished folders, and missing projects make the code and change counts partial. A project whose Git data is gone for good stays marked as missing until you switch Telemetry off and on again. Switching it off deletes the counts kept so far. Switching it on counts anew from the chats and Git history still on this computer, so the changes of that project are no longer in it.

bld reads the history of the project folders in your settings with Git, including links and shared Git folders outside them. It keeps only counts, times and commit ids. If you moved a chat folder yourself with `CLAUDE_CONFIG_DIR`, `CODEX_HOME` or `GEMINI_CLI_HOME`, its path stands in the job file and in setup's own record until you switch Telemetry off or run undo.

The telemetry folder belongs to bld, so keep nothing of your own in it. Switching Telemetry off deletes `summary.json`, `tokens.json`, `repos.json` and bld’s own marker and temporary files there. It leaves every other file. bld recognises its telemetry folder only by its number on the drive. If you replace that folder with your own, the new one can get the same number. Switching Telemetry off or running undo can then delete files in it that have the same names as bld's: those three, `on`, `off`, `lock` and bld's temporary names. If you edited the job file, bld stops counting but leaves that file for you to delete. Each Git call ends after 2 seconds, but its memory has no ceiling of its own.

If the summary file is damaged or cannot be read, Telemetry can still show old or wrong numbers, and the mark beside the time can stay green.

Usage stamped more than 5 minutes ahead of this computer’s clock may be missing. It can also delay later usage of the same chat.

Do not move or replace bld’s folder while a bld command runs. A count under way could then still save numbers after you switched Telemetry off.

An agent can fake the numbers. Lines of code say nothing about quality. Run `bld telemetry off` to remove the counts and leave the chats alone.

## Devices and computers

- **Device list.** Only admit devices you control on your Tailscale network. Never admit a computer running agents. A program there could act as you.
- **All addresses of a device.** You admit a device as a whole. A yes in setup admits every address Tailscale names for it, also one you removed by hand from the window's settings. To shut a device out, untick it in setup. If you lost it, remove it in Tailscale first.
- **Phone answers.** To answer Claude Code, answer local Codex permissions or message Gemini from the window, turn on phone answers in a terminal. Some permission requests still require the terminal, including very long ones and ones that appear to contain a password. An admitted device can answer Pi Durable agents, write to them and pause them immediately. It can also use the window's own functions, such as starting projects, storing or deleting keys and switching extensions, even while `bld answers` is off.
- **Phone starts.** This switch is separate from phone answers and starts off. Anyone with your unlocked, admitted phone can then start agents in the folders you chose on the main computer. They can use up your allowance. Turn it off with `bld setup`. Running lanes stay open.
- **Other computers.** To show another computer’s lanes and read its Claude Code chats and the current chats of running Codex and Gemini lanes, confirm in a terminal on that computer and enter its password if `sudo` asks. bld uses your existing SSH login and adds none. [Joining computers](computers.md) explains the separate choice to allow answers for 30 days. Saying yes during `bld join` also enables phone answers on the joining computer if they were off.
- **Mac crashes.** If the window crashes or someone kills it, its private address can stay active. Until the window returns, another program on that Mac could take its port and obtain your phone’s key. `bld check` reports this only while the program holds the port. Follow the [recovery steps](help.md#another-program-got-the-windows-address-mac).

## Agents and messages

- **Identity.** bld never types into a terminal or presents a message from one agent to another as yours. Messages name the sender. bld can wake Claude Code and Pi Durable. Idle Gemini waits for the next prompt.
- **MCP.** bld cannot wake an agent connected through MCP. Any program running as your user can start the same `bld mcp NAME` command. A message counts as read once bld hands it to the agent’s program, even if the program has given up waiting.
- **Terminal commands.** When checking who typed a command, bld recognises agents by program name and cannot recognise every agent.
- **Crashes and moves.** If bld crashes during handover to Claude Code or Gemini, a message marked `unknown` is not offered again and may never have arrived. A hook marks a message read after it writes the text. If you cancel or quit then, the agent may never act on it. Pi Durable can collect a message it has not confirmed again, with the same request ID to prevent duplicates. If an agent asks a question in the moment its chat moves to another lane, the card can appear under the old lane and cannot be answered there. The same can happen when you take back another computer’s right to answer while one of its answers still waits.
- **Local programs.** Any program running as your user can change bld and the files of its window. bld checks only the saved commit of the window, so it does not notice when another program has changed the window’s files. Anyone who can write to bld’s database as your user can also record an answer there. bld does not protect you from that.
- **Claude Code settings.** A session using a different `CLAUDE_CONFIG_DIR` from the one used during setup gets no lane.
- **Unusual program names.** bld relies only on its session records to identify Pi Durable agents running under an unusual name. The same applies to Claude Code if its executable is named something other than `claude` and sits outside all its usual folders. If the database is missing or damaged, bld mistakes those agents for you.
- **Missing history.** If you move the database away or restore an older copy, bld loses track of previous sends. Check the chat before resending. Restoring an older copy can deliver a message between agents twice.
- **Your own `ULTIMATE_USER_HOME`.** bld supports it only in part. It looks for running Pi Durable agents only in the default place, and a lane that an agent starts does not get your setting.
- **Pi Durable extensions.** Anyone who can write to `.ultimate/extensions` in a trusted Pi Durable project can speak as that project’s lane. That access never lets them speak as you.

## How far it is tested

- **Virtual Linux machines.** Setup with its page, restart and removal, each on a fresh machine. The model, Tailscale and the phone were simulated.
- **One try by the owner.** A virtual Mac with a real iPhone, real Tailscale and real Claude Code. Setup, pairing, answering a question, allowing one command and removing the phone worked.
- **Alerts.** They were refused on that iPhone. After a repair, a test alert arrived once on the owner's iPhone, from their own copy with the same alert code. This public version has not been tried for it.
- **After a restart.** bld did not open on the phone in the first moments after that Mac restarted. The cause is not known.
- **Not done.** Nobody outside the project has audited bld.

## Commands

Run setup, service commands and undo in your own terminal. Replace `NAME` with the session or device name.

| Task | Command |
| --- | --- |
| Check requirements and settings | `bld check` |
| Install or change settings | `bld setup` |
| Set up entirely in the terminal | `bld setup --terminal` |
| Start Claude Code in an example project | `bld start finance-app ~/projects/finance-app` |
| Open a session | `bld open NAME` |
| Close a Codex or Gemini lane | `bld close NAME` |
| List sessions | `bld lanes` |
| Allow or stop phone answers to Claude Code and local Codex permissions, and messages to Gemini | `bld answers on` or `bld answers off` |
| Check, start or stop Telemetry | `bld telemetry`, `bld telemetry on` or `bld telemetry off` |
| Manage devices | `bld phone add`, `bld phone list`, `bld phone remove NAME` |
| Start or stop the window | `bld service start` or `bld service stop` |
| List linked computers | `bld computers` |
| Remove bld | `bld undo` |

For `bld computers add`, `bld computers remove`, `bld join` and `bld leave`, follow the [multi-computer instructions](computers.md).
