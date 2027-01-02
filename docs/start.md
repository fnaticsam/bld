# From nothing to the first question on your phone

You need one Linux or Mac computer that stays on, a phone, and a free [Tailscale](https://tailscale.com) account. Tailscale is a private network between your own devices. bld never uses a public address.

## 1. Look at what is missing

**On a new Mac,** the first `git` or `./bld` opens Apple's installer for the command line tools, often behind the Terminal window. Click **Install**, then **Agree** to Apple's licence, wait until it is done, and run the command again.

Get this repository, open a terminal in its folder and run:

```sh
./bld check
```

Each line says `working`, `off`, `old`, `missing` or `broken`, or `note` for something only you can judge, with the command that helps below it. bld names these commands and never runs them for you. You need Node 26, pnpm, Python 3.9 and tmux. Install Claude Code if you choose it. Use Git 2.54 or newer for Pi Durable agents so their Git hooks work. Ubuntu 26.04 comes with 2.53. The Git line in `bld check` shows how to get the newer version.

**Homebrew,** which most lines for a Mac need, has a line of its own when it is missing. Its installer ends with "Next steps": run the lines it prints there, then open a new terminal. Later, `brew install` can ask whether to go on: answer `y`.

**Log in to Tailscale before setup:** `sudo tailscale up` on Linux, in the Tailscale app on a Mac.

The installer of Claude Code can end with a line of its own that puts `claude` on your PATH. Run that line too, then open a new terminal.

Sign in to your agents as usual, for example by running `claude` once. bld never touches those logins.

**On a Mac,** do all of this in the Terminal app on the Mac's own screen, not over ssh. Over ssh the Keychain is locked and Claude Code reads as signed out.

## 2. Set it up

```sh
./bld setup
```

Setup opens a page in your browser and leads you through it. Keep the terminal open until it is done: the page only takes your choices, and the terminal does the work. Page closed? Press Enter in the terminal, and it opens again where you were. Only this computer can open the page, and it ends with setup.

**No browser on this computer,** as on a server that you reach over ssh? Setup prints one `ssh` line. Run it on your own computer, then open the address below it there. Do that only on a computer that is yours alone.

**Rather without a browser?** `./bld setup --terminal` asks for the same choices in the terminal. On a Mac over ssh, setup does that by itself. In the terminal, setup ends before your phone and the first question, so do steps 3 to 5 yourself.

It asks for:

- your projects. Setup lists the ones it finds, and you can choose another folder of your home. In the terminal, write their numbers or names, with commas between them, or a full path like `/home/you/projects/shop`; a project outside your home that setup did not find can be named only there. It finds folders with a `.git` that Claude Code knows, that are in your terminal's folder, or that are in a usual place such as `~/projects`, `~/code` or `~/GitHub`. It does not look in Documents, Desktop or Downloads;
- which agents you use in these projects: Claude Code, built-in Pi Durable agents and, if installed, Codex and Gemini CLI;
- in the terminal only: a fixed port for each project's Pi Durable agent, and your Tailscale login. Take what it offers, as the page does;
- the devices that may open bld: your phone and your laptop. A phone that is not in Tailscale yet comes later, in step 4. While Tailscale is off or not signed in on this computer, `bld setup --terminal` still goes on without a phone. **Never choose a computer that runs agents.** A program there could open bld in your name;
- whether Claude Code lanes may use six bld commands without asking you: send, read, reply, ask, withdraw and verify. If you say no, a lane that wants to reply waits for you in its terminal;
- whether you want the three starter skills: Grill Me, Quiet UI and Feedback. Setup links them for the agents you chose, and leaves a skill of your own with the same name alone. Say no at a later setup and the links go.
- whether a phone you let in can start agents in the folders you chose. This starts off.
- whether to show [Telemetry](#telemetry). It starts off.

The first setup downloads about 700 MB from npm and GitHub. If that breaks off, run it again: what is already downloaded is kept.

Then the terminal shows every file it will change, with one line on each, and the full path of each project you chose. What counts is what stands there, not the page. With `--terminal`, answer `all` to read every line of the new files. Nothing is written until you say yes and type this computer's password, in the terminal and never on a page. The system itself asks for the password, through `sudo`, and bld never sees it. Without this password nobody can say yes here. Where `sudo` asks for no password, as on many cloud computers, setup says so and goes on: an agent there could do what you do. `bld undo` never asks for a password.

Run setup, undo and `bld service` in a terminal of your own, never through an agent. You can run it again at any time, also to change an answer.

**On a Mac,** macOS says twice during setup that "env" can run in the background. That is bld: its window and its terminals. Leave it on in System Settings > General > Login Items & Extensions, under App Background Activity.

The page then goes on with your phone, the first question, and what is left for you: steps 3 to 5 below. You can skip that there and do it later.

Open a new terminal afterwards. If `bld` is not found there, add `~/.local/bin` to your PATH.

## 3. Finish what only you can do

Setup ends with a list, "Left for you". `bld check` shows it again.

**On Linux**

- `sudo tailscale serve ...` gives bld its private address. Copy the whole line from `bld check`.

**On a Mac**

- `sudo pmset -c sleep 0` keeps the Mac awake on mains power. `bld check` also says how to get your old value back.
- Keep a MacBook plugged in and its lid open. A closed MacBook sleeps and every lane stops. `sudo pmset -a disablesleep 1` prevents that too, but a closed MacBook at work gets warm and an unplugged one runs empty. `sudo pmset -a disablesleep 0` takes it back.
- After a restart, also one by a macOS update, log in on the Mac's screen. The window comes back then.

## 4. Open it on your phone

1. Install Tailscale on the phone and log in with the same account.
2. Tell bld that this phone may open it.
   - **With a Mac:** run `bld phone add` in the Mac's terminal. If bld does not know the phone yet, choose it from the list and agree to the new list of devices. Then the system asks for the Mac's password, the window starts again if it has to, and bld shows a code that works once, for five minutes.
   - **With Linux:** if you did not choose the phone in setup, run `bld phone add` and choose it now. It needs no code. Where `sudo` asks for no password, run `bld setup` again instead and choose it there.
3. Run `bld check` in a second terminal. The line `private address` shows an address that starts with `https://`. Open it on the phone.
4. **iPhone:** open the address in Safari, tap Share, then **Add to Home Screen**, and leave **Open as Web App** on. From now on open bld from that icon: only there can an iPhone show alerts.
5. **Only with a Mac:** type the code in bld on the phone, inside the Home Screen app. If the five minutes are over, run `bld phone add` again.
6. In bld on the phone, open Settings, then Notifications, and switch on **Notify this device**.

## 5. Your first question

To answer Claude Code, answer local Codex permission requests or send Gemini a message from the window, turn on phone answers. If you did not do that in setup, type this yourself in a terminal without an agent.

```sh
bld answers on
```

Pi Durable agents have no such switch: a device you let in can answer them, write to them and pause them immediately.

If you allowed phone starts, tap **+** in the window. Choose a project and, if there is a choice, an agent. The phone remembers that choice. You can give Claude Code a first message while phone answers are on.

The lane takes the folder’s name. If it is running, tap **Open**. A new start opens a fresh chat. For another name, use the terminal. If the agent asks you to sign in or trust the folder, run `bld open NAME` on the main computer and answer there.

To start a lane in the terminal, run the following command. The lane keeps running when you close the terminal.

```sh
bld start finance-app ~/projects/finance-app
```

For a Pi Durable agent, add `--agent ultimate`.

For Codex, choose it in setup and run `bld start garden --agent codex ~/projects/garden`. Use a name no other agent has. Open it with `bld open garden` and end its pane with `bld close garden`. After `bld close`, `bld start` opens a new chat, and `/resume` in Codex brings back the old one. Write in Codex itself. On a joined computer, the main window can show the lane and read its current chat while it runs.

Setup adds one permission hook to `$CODEX_HOME/hooks.json` (normally `~/.codex/hooks.json`). In Codex, open `/hooks` and trust the bld permission hook to answer from your phone. Until then, answer in Codex as usual. If you turned answers on before this update, run `bld answers on` again. It lasts 30 days.

When you’re away, the Inbox can show the request first. Tap **Yes, once** or **No**. To answer in the terminal instead, attach to the lane or press any key there. Check the chat to see what Codex did.

For Gemini CLI, choose Gemini in setup. Run setup again if you used 0.3.10, then restart Gemini. It shows the hooks it will add to `~/.gemini/settings.json` and backs up the file first. If you use `GEMINI_CLI_HOME`, set it before setup. It names the folder containing `.gemini`.

Run `bld start garden --agent gemini ~/projects/garden`. Use `bld lanes` to see its state, `bld open garden` to type or give permission and `bld close garden` to end the pane. A new start opens a new chat. Use `/resume` in Gemini to pick an earlier one.

Gemini can use `bld send` and `bld reply`. New messages reach it when its turn ends or at the next prompt. bld cannot wake idle Gemini. A message from the window waits for that chat. A message from another lane waits for the lane.

For Claude Code, tell the agent: "Ask me whether to plant tomatoes or beans." The question appears in the Inbox on your phone. Tap an answer, and the agent goes on with it.

Something does not work? See [help](help.md).

## Add another agent through MCP

MCP works only outside bld lanes. For a separate Gemini CLI, choose a name no lane uses and run these commands in your terminal.

```sh
bld mcp allow finch
gemini mcp add bld bld mcp finch
```

Confirm the first command, then start Gemini CLI and ask it to call `list_lanes` or `read_messages`. Other lanes can write to `finch` with `bld send finch`. To disconnect it, run `bld mcp remove finch`.

## Telemetry

To see tokens, lines of code and finished changes, tick **Show Telemetry** during setup. Or run `bld telemetry on` in your own terminal. It asks first. The window picks up the change without a restart. Reload the page if needed.

Every five minutes bld reads your agents’ chats and projects on this computer. Nothing is sent away. Every device you let into the window can see the numbers and project names. [What it keeps and misses](limits.md#telemetry)

Run `bld telemetry` to see when it last counted. Run `bld telemetry off` to stop counting and delete the counts. Undo does the same. Neither changes your agents’ chats.

## More than one computer

One window can also show the lanes of your other computers, over the ssh you have: see [several computers](computers.md).

## Updating

In bld's folder, run `git pull` and then `./bld setup`. It offers your old answers again. Your lanes keep running, except one that was started from inside the window: it ends when the window restarts, and setup names it and asks you first. The address on your phone stays the same. The first page after an update can take some seconds.

The files of earlier versions stay in `~/.bld/window`, one folder of about 650 MB for each, because a Pi Durable agent may still run from one. The folder that the window uses now has the name this shows:

```sh
grep '"commit"' ~/.bld/settings.json
```

This shows every agent that runs from one of them, with the folder in its line. You can delete an older folder that no line names:

```sh
ps -Aww -o pid=,command= | grep '[.]bld/window'
```

## Taking it away

`bld undo` puts back every file that setup changed (from settings that you changed since, it takes only what bld had added, and keeps a copy) and removes the window's service. It leaves `~/.bld/window` and `~/.bld/project` in place, because a Pi Durable agent may still run from the first and the second can hold work of yours. It shows the size of each and the line that deletes it. It ends the lanes that run in bld's terminals, after it has named them; go on with a Claude Code session with `claude --resume` in its folder. Your agents' chats and logins stay. It asks before it deletes the notebook with your messages and questions and the window's own chats, and it names everything that it leaves. It deletes only what setup noted as made by bld.
