# bld

Your coding agents work on a computer that stays on. Their questions reach your phone.

- **Lanes.** A lane is a coding agent at work in one of your projects. `bld start garden` starts one that keeps running when you close the terminal or your laptop.
- **Messages.** Lanes send each other short messages. None arrives twice. Each has its sender on it and wakes an agent that is idle.
- **One Inbox.** When an agent needs a decision, the question waits on your phone. Tap an answer and the agent goes on.

It works with Claude Code and with [Ultimate](https://github.com/HazAT/ultimate), on Linux or a Mac. Codex comes later. One window can also show the Claude Code lanes of [several computers](docs/computers.md).

> **An early version.** Read what setup shows you before you say yes.

## Start

```sh
./bld check    # what is missing, and the command that gets it
./bld setup    # asks, shows every change, then makes it
```

[From nothing to the first question on your phone](docs/start.md) has every step, also for the iPhone's Home Screen. [Help](docs/help.md) goes by what you see.

Setup also offers three starter [skills](skills/README.md): Grill Me asks you what decides a build, Quiet UI makes screens calmer, and Feedback pins comments on a prototype. A skill of your own with the same name stays.

## Commands

```
bld setup | check | undo        install, test and remove it
bld setup --terminal            the same setup, with its questions in the terminal
bld start NAME | open NAME      start a lane, or look at it
bld lanes                       what is running
bld answers on | off            let your phone answer Claude Code
bld phone add | list | remove   let in a phone, with a code on a Mac
bld service start | stop        the window
bld computers [add | remove NAME]   lanes of other computers in this window
bld join MAIN CODE | leave      on another computer: let only MAIN in, or nobody
```

## What it does to your computer

- Everything of its own is in `~/.bld`. Setup shows each other file it changes, keeps a copy, and `bld undo` puts it back byte for byte. If you changed it since, undo takes out only what bld had added.
- Only your listed devices can open the window, over your own private Tailscale network. There is no public address and no account with us.
- Your phone can read at once, but it answers Claude Code only after your yes in a terminal: when setup asks, or with `bld answers on`. Ultimate has no such switch: a device you let in can answer its agents, write to them and pause them at once.
- bld never types into a terminal, and a message from one agent is never shown to another as yours.
- Another computer shows its lanes in your window only after your yes in a terminal there, with its password where `sudo` asks for one. bld then uses the ssh login you have, and adds none.
- A Claude Code session that runs with another `CLAUDE_CONFIG_DIR` than the one at setup gets no lane.
- A program that runs as your own user can change bld, and whoever can write bld's notebook as your user can also store an answer there. bld does not protect you from that.
- On a Mac, a window that is killed or crashes cannot take its private address away first. Until it is back, a program on that Mac could take its port and get the key of your phone. `bld check` says so only while that program still has the port.
- An agent can open a terminal of its own and start `bld undo` there. It gains no rights by that, but your bld is gone until you set it up again.
- An Ultimate that was started under an unusual name, or a Claude Code whose program file is not called `claude` and is in none of its usual folders, is known only by its session in bld's notebook. While the notebook is damaged or gone, bld takes it for you.
- After bld's notebook was moved away or an older one was put back, bld does not know what was sent before. Look in the chat before you send something again. With an older one, a message between lanes can arrive a second time.
- Whoever may write into the add-on folder of a trusted Ultimate project (`.ultimate/extensions`) may speak as that project's lane, but never as you.

The program is Python with its standard library only. The window is a separate program with a repository of its own.

## Thanks

The window is built on [Ultimate](https://github.com/HazAT/ultimate) by Daniel Griesser, and Ultimate on [Pi Durable](https://earendil.com/posts/pi-durable/) by Earendil. Thank you both. bld is a separate project, not made or endorsed by them.

MIT, see [LICENSE](LICENSE).
