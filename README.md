# bld

bld puts your Claude Code sessions in one window, lets them message each other and sends their questions to your phone.

Use a Linux computer or Mac that stays on. Close your terminal and they keep working. When an agent needs a decision, tap an answer in the Inbox on your phone.

**Which agents:**

- **Claude Code** works today.
- **Pi Durable** works today through [Ultimate](https://github.com/HazAT/ultimate/tree/durable), an open source coding agent built on it. You don't need it to use bld with Claude Code.
- **Codex** is planned for January.

**Early version.** Nobody outside the project has audited its security. Read what setup shows you before you say yes.

- **Tested:** setup, restart and removal on fresh virtual Linux machines with a simulated phone, and one try by the owner on a virtual Mac with a real iPhone.
- **Known problems:** alerts failed on that iPhone, and the repair has not been tried on one yet. After a restart, bld did not open on the phone in the first moments. The cause is unknown.

[What was tested](docs/limits.md#how-far-it-is-tested)

## Start

**Before you clone**, get Git and Python 3.9 or newer. On a Mac, use Terminal on the Mac itself.

```sh
git clone https://github.com/fnaticsam/bld
cd bld
./bld check
```

**Before setup**, follow the install instructions from `check`. You need Node 26, pnpm 10 or newer, tmux 3.2 or newer, and Claude Code. If you want Ultimate too, or instead, it asks for Git 2.54 or newer. Sign in to your agents. Use the same free [Tailscale](https://tailscale.com) account on the computer and phone.

```sh
./bld setup
```

Choose your projects in the browser. Keep the terminal open. Setup shows every change there before you approve it. It installs the [window](https://github.com/fnaticsam/bld-window) and starts it as a service. Run `bld undo` to remove it and restore your settings.

[Connect your phone and try your first question](docs/start.md). On a Mac, run `bld phone add` and enter the code on your phone.

## Who can answer

- **Access.** Only devices you let in can open the window over your own Tailscale network. No public address. No account with us.
- **Claude Code.** Your phone can read immediately. It can answer only after you say yes in a terminal. Approve during setup or run `bld answers on`. Permission lasts 30 days.
- **Pi Durable agents** (Ultimate) have no such switch. A device you let in can answer them, write to them and pause them immediately.

Read the [security limits](docs/limits.md), including what other programs on your computer can do.

## Working with agents

A **lane** is one agent session in a project. Run `bld lanes` to list sessions. One window can show Claude Code sessions on [several computers](docs/computers.md).

Setup offers three optional skills and keeps yours if the names match.

- [Grill Me](skills/grill-me/SKILL.md) asks what to build before work starts.
- [Quiet UI](skills/quiet-ui/SKILL.md) simplifies screens.
- [Feedback](skills/proto-feedback-kit/skills/proto-feedback/SKILL.md) pins comments to prototypes.

[Commands and limits](docs/limits.md) · [Troubleshooting](docs/help.md)

## Thanks

Thanks to Daniel Griesser for [Ultimate](https://github.com/HazAT/ultimate/tree/durable), which powers the window, and to Earendil for [Pi Durable](https://earendil.com/posts/pi-durable/), which powers Ultimate. bld is a separate project. Neither made or endorsed it.

[MIT license](LICENSE)
