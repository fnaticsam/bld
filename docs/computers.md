# Lanes of several computers in one window

One computer has the window: the main one, called `studio-mac` here. Another one, `spare-box`, joins it. Then the window on your phone also shows the Claude Code lanes of `spare-box`: their state, chats, questions, permission requests and messages. Pi Durable agents there show their name, project and state only. For Codex and Gemini CLI, the window shows the lane’s state and lets you read its current chat while it runs. Start, write, answer and close it on the computer running the lane. Pictures stored in separate files stay there.

For Codex, both computers need bld 0.3.9 or later. For Gemini, both need 0.3.11 or later. Older versions still show the lanes they know.

**Already joined?** Updating alone keeps Gemini private. Run `bld join` again on the joined computer and agree to share the chats. The same goes for Codex if you joined before 0.3.9. You can say no to answers and still share chats. Choose the agents in `bld setup` there to start their lanes.

Gemini can change or remove earlier messages. To show the right pages, the window reads the whole chat, up to 8 MiB. For larger chats, read the messages in Gemini itself.

Not yet possible from the window: starting or closing a lane on the other computer.

## What you need

- **ssh from the main computer to the other one,** without a question: `ssh spare-box true` must end without asking anything. bld uses your ssh for this. It writes nothing in `~/.ssh`, accepts no host key for you and types no passphrase.
- On the other computer: Python 3.9, tmux, Git and Claude Code. No Node, no window, and no port of bld's.

**Think about this first.** Where this ssh exists already, bld adds no login. Where you switch it on for bld, that is a full login, on a Mac perhaps from every network it is in. Every program that runs as you on the main computer, agents included, can then log in to the other one. If you do not want that, give that computer a bld and an icon of its own.

**A computer whose lanes the window shows cannot be a device that opens the window.** Agents run on it, and a program there could answer in your name. bld refuses it in setup, at `bld phone add` and at `bld computers add`. It knows the computer by its name and by the `HostName` in your ssh settings, and compares every address that Tailscale lists for it. If neither is its name or address in Tailscale, as with an address of your home network or behind a `ProxyJump`, bld cannot see that it is the same one: then take care yourself not to choose it. `bld computers add`, `bld phone add` and setup, in the terminal and on its page, say so when that is the case. While Tailscale does not say which addresses the main computer has, because it is off or nobody is signed in, bld takes no new device and no new computer. Only while no device at all is on the list, a new computer still comes in. Taking one off never waits for Tailscale. If bld cannot write the list, it says that the device is still let in. If such a computer or the main computer itself is on the list from before, `bld check` says so. So open the window on your phone, or on another device of yours where no agents run. Opening it on the main computer itself is no way out: on Linux the window refuses that too, for the same reason. On `spare-box` you still have its own lanes in the terminal: `bld lanes` lists them, and `bld open NAME` shows one. If you give the window a public address of your own, its sign-in page decides who gets in, not the device list.

The name you use for ssh is the name on the screen. It has small letters, digits and dashes. If you reach the computer under another name, add this to `~/.ssh/config` on the main one:

```
Host spare-box
    HostName spare-box.example
    User you
```

## Join

1. On the main computer: `bld computers add spare-box`. It tries ssh, says what is wrong, and shows a line. The code in it works for one hour.
2. On the other computer, paste the line in a terminal. It gets bld and ends like `./bld join studio-mac 7KQM-2RXP-9TFW-H4CD`. If bld is there already, run only the last part in its folder.
3. Read what it shows: every file it will change, and what the main computer may do. After your yes, type the password of this computer. Where `sudo` asks for none, a `y` is enough. That proves nothing, and bld says so.
4. It always asks one more thing: **may the main computer answer here, for 30 days?** With a no it can only look: at the chats and questions, and at permission requests with the whole command. A request that is too long or holds hidden characters comes without its text. With a yes you can answer the Claude Code lanes of `spare-box` from your phone, approvals included. That needs answers to be on there, so a yes switches them on. If that computer has a bld of its own, this also switches answers on for the phone of that bld. After a no it can only look, also when it was allowed to answer before. **Only answering ends after the 30 days.** Looking goes on until you run `bld leave` there or `bld computers remove spare-box` on the main computer. Until then, an old copy of the main computer's `~/.bld` can read there too, for anyone who also has its ssh login. If `remove` says that `spare-box` did not hear it, only `bld leave` there ends that.

A bld of its own on that computer stays as it is. A computer can join only one main computer. When you paste a line for a second one, bld first names the one it replaces. **The old one stays in until you have answered the last question,** also when the new line is for the same computer. To shut it out at once, run `bld leave` first. If the new one does not come in within the hour, none is connected: make a new line on it and paste that. A join that breaks off before its end lets nobody in. Paste the same line again and it goes on.

## Later

- **Update:** in bld's folder on the other computer, `git pull && ./bld join`, without a name. The connection stays. It asks for the password and the 30 days again. A computer with a bld of its own runs `./bld setup` first.
- **Another 30 days, or no more answers:** `bld join` there.
- **See how it is:** `bld check`, on both.
- **Take one out:** `bld computers remove spare-box` on the main computer, or `bld leave` on the other one. `bld leave` works at once, also when the main computer is gone. The ssh login stays, because bld did not make it. Removing a computer does not remove a paired device. For that: `bld phone remove NAME`. Do not run `bld computers remove` while setup is at work: the computer would stay ticked in setup and keep an empty entry in the window.
- **Take bld away there:** `bld undo` puts every file back.
- **Take bld away on the main computer:** `bld undo` tells every other computer, all at once, and says which ones confirmed that they shut it out. **One that did not answer stays open:** whoever puts a backup of the old `~/.bld` back can read its lanes until `bld leave` is run there, and answer until the 30 days are over. Run `bld check` there first: `bld leave` shuts out whoever is let in, so run it only if the line "main computer" names the computer you took bld away from, not another one.

Files and pictures from the phone go by plain ssh, so they can arrive also while answers are off. They stay in `~/.local/state/cockpit-files`.

## Five limits

- If bld is asking `spare-box` something at the moment you remove it, the ssh connection can open once more. Nothing can be asked over it through bld any more, and it closes by itself after a little more than a minute.
- If your ssh reaches a computer through a `ProxyCommand` of yours, and that command ignores that its input is closed, it can stay behind when bld gives up waiting. Then end it yourself.
- The computers that you join must be yours, all of them. One that knows the session id of a lane on another one can claim that lane as its own, and hide it in the window. It cannot do this to a lane of the main computer.
- If a message or an answer gets no reply and you send it again, `spare-box` can refuse the second try. The window then says "Not confirmed" and not why, because the first try can still arrive. Look in the chat before you send anything else.
- If a clock is set back after a send without a reply, on the main computer or on `spare-box`, bld can say "Not confirmed" until the clock has passed the time of that send, also when nothing arrived. Look in the chat before you send it again.

## The main computer is lost or stolen

`bld leave` alone does not lock it out: its ssh key still works, and a connection that is open stays open, also without the key.

Lost studio-mac? Run `bld leave` here, take every key of it out of `~/.ssh/authorized_keys`, remove it in Tailscale, and restart this computer: that ends the connections it has open.
