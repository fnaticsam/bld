# bld

bld puts your Claude Code and Pi Durable agent sessions in one window, lets them message each other and sends their questions to your phone.

Use a Linux computer or Mac that stays on. Close your terminal and they keep working. When an agent needs a decision, tap an answer in the Inbox on your phone.

**Which agents:**

- **Claude Code** works today.
- **Pi Durable agents** come with bld. On the command line they are called `ultimate`.
- **Codex** shows its state and current chat in the window, including on joined computers. Write in Codex itself. On the computer with the window, your phone can answer a permission request while you’re away.
- **Gemini CLI** shows its state and current chat in the window, including on [joined computers](docs/computers.md). On its own computer it also takes messages from the window and from other lanes. An idle Gemini gets them at your next prompt. Give permission in Gemini itself.

**Early version.** Nobody outside the project has audited its security. Read what setup shows you before you say yes.

- **Tested:** setup, restart and removal on fresh virtual Linux machines with a simulated phone, and one try by the owner on a virtual Mac with a real iPhone.
- **Alerts on an iPhone:** they failed in that try. After a repair, a test alert arrived once on the owner's iPhone, from their own copy with the same alert code. This public version has not been tried for it.
- **Known problem:** after a restart, bld did not open on the phone in the first moments. The cause is unknown.

[What was tested](docs/limits.md#how-far-it-is-tested)

## Start

**Before you clone**, get Git and Python 3.9 or newer. On a Mac, use Terminal on the Mac itself.

```sh
git clone https://github.com/fnaticsam/bld
cd bld
./bld check
```

**Before setup**, follow the install instructions from `check`. You need Node 26, pnpm 10 or newer, and tmux 3.2 or newer. Install Claude Code if you choose it. Use Git 2.54 or newer for Pi Durable agents so their Git hooks work. Sign in to your agents. Use the same free [Tailscale](https://tailscale.com) account on the computer and phone.

```sh
./bld setup
```

Choose your projects in the browser. Keep the terminal open. Setup shows every change there before you approve it. It installs the [window](https://github.com/fnaticsam/bld-window) and starts it as a service. Run `bld undo` to stop it and restore your settings. It asks before it deletes the window’s chats. It leaves the folders `window` and `project` and what pnpm downloaded, and names those it finds.

[Connect your phone and try your first question](docs/start.md). On a Mac, run `bld phone add` and enter the code on your phone.

## What your phone can do

- **Start a lane.** This is off by default. Turn it on in `bld setup` to let an admitted phone start Claude Code, Codex or Gemini with **+**. Only the agents and folders you chose on the main computer are available.
- **Access.** Only devices you let in can open the window over your own Tailscale network. No public address. No account with us.
- **Claude Code.** Your phone can read immediately. It can answer only after you say yes in a terminal. Approve during setup or run `bld answers on`. For a joined computer, run `bld join` there. Permission lasts 30 days.
- **Codex.** In Codex, open `/hooks` and trust the bld permission hook to answer from your phone. Run `bld answers on` again if you allowed Claude Code only. Press any key in the lane to answer there instead.
- **Pi Durable agents** have no such switch. A device you let in can answer them, write to them and pause them immediately.

Read the [security limits](docs/limits.md), including what other programs on your computer can do.

## Working with agents

A **lane** is one agent session in a project. Run `bld lanes` to list sessions. One window can show lanes on [several computers](docs/computers.md). Pi Durable agents can [merge their own finished work](docs/landing.md).

Setup offers three optional skills and keeps yours if the names match.

- [Grill Me](skills/grill-me/SKILL.md) asks what to build before work starts.
- [Quiet UI](skills/quiet-ui/SKILL.md) simplifies screens.
- [Feedback](skills/proto-feedback-kit/skills/proto-feedback/SKILL.md) pins comments to prototypes.

[Commands and limits](docs/limits.md) · [Troubleshooting](docs/help.md)

[MIT license](LICENSE)
