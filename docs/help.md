# Help, by what you see

Run `bld check` first. It looks at every part, changes nothing, and puts the command that helps under each problem. The words below are the same.

## On the phone

| You see | Why | What to do |
|---|---|---|
| The page does not open | Tailscale is off on the phone, or the computer sleeps or is off | Switch Tailscale on. Then run `bld check` on the computer |
| The page does not open, and check says "No private address leads to the window yet" | The one Tailscale command was not run | Linux: run the `sudo tailscale serve` line that check shows. Mac: `bld service start`, then wait a minute |
| The page does not open, and check says "This computer has another name in Tailscale now" | The computer was renamed. Tailscale keeps the old name in what it serves | Read what else the reset takes away, then run the line that check shows. Open the new address on the phone and add the icon again. With a Mac, pair the phone again too |
| "Something else has the private port" (Linux) | Something is served at that number already. Check names it, and its line takes all of that away | If you need none of it, run the line. If something of your own is there, move it first, as in the next row |
| The page does not open, and something of your own stands under a path, such as `/mine`, at the same number as bld in `tailscale serve status` | The window needs that number for itself alone, and check may not say so. A line from check that ends in `off` without `--set-path` would take your path away too | Move your path to a number that is not in that list: `sudo tailscale serve --bg --https=OTHER --set-path=/mine TARGET`, then `sudo tailscale serve --https=NUMBER --set-path=/mine off`. Then run `bld service start`, and `bld check` for what is still missing. On a Mac leave out `sudo`, and if the terminal does not find `tailscale`, write `/Applications/Tailscale.app/Contents/MacOS/Tailscale` instead |
| "403", or "cockpit.devices does not list this device" | This phone is not one of your allowed devices | Log in to Tailscale on the phone with your own account. Then choose it on the computer: `bld phone add`, or `bld setup` where `sudo` asks for no password. Never add a computer that runs agents |
| "Forbidden", right after a restart of the computer | The computer has just started again | Wait a few seconds, then open the page again |
| You lost the phone | Until you take it out, whoever can open it can use bld | First remove it in Tailscale, at <https://login.tailscale.com/admin/machines>. Then take it out of bld. **Computer with Linux:** run `bld setup` and take its tick away where you chose your phone; `bld phone remove` does not know it there. **Mac:** `bld phone list`, then `bld phone remove NAME` |
| It asks for a code (Mac) | This phone is not paired | `bld phone add` in the Mac's terminal. The code works once, for five minutes |
| It asks for a code again, after pairing in Safari (Mac) | The Home Screen app may keep its own sign-in | Pair again inside the Home Screen app |
| You can read but cannot answer Claude Code, answer Codex permissions or message Gemini | Answering is off, or its 30 days are over | `bld answers on`, typed by you in a terminal without an agent |
| A question in Claude Code's terminal closes by itself, and the agent asks it again in other words | It had quotation marks, a line break or the same words twice, which a phone cannot show safely. While your phone may answer and the window is open to it, bld sends such a question back, at most twice in a row. Then it stays in the terminal | Nothing, or answer it there. After `bld answers off` such a question stays in the terminal |
| No alerts on an iPhone | iPhones allow them only for an app on the Home Screen | Share, **Add to Home Screen**, open bld from the icon, then Settings, Notifications, **Notify this device** |

When a question in a terminal changed just before you pressed Send, the window may say that your answer may have arrived, although nothing was sent. Look in the chat.

For programs: `bld phone list --json` gives each paired device that still gets in, as `[{"name": ..., "paired": ...}]` with the time of its pairing in seconds since 1970. After an error the list is missing and the exit code is not 0. On Linux it stays empty: no device is paired there, because the window knows each one by its Tailscale address.

## Lanes and messages

| You see | Why | What to do |
|---|---|---|
| No **+** in the window | Phone starts are off or no agent can start here | In `bld setup` on the main computer, choose a project and Claude Code, Codex or Gemini. Allow phone starts and reload the window. |
| A start is waiting | The agent may need a login or a decision about trust | Run `bld open NAME` on the main computer. Use the folder’s name. If the lane ended, check `bld lanes` before starting again. |
| Codex only asks in the terminal | The hook needs trust, the switch predates this update or the terminal is active | Choose Codex in setup. In Codex, open `/hooks` and trust the bld permission hook. Run `bld answers on` again and detach from the lane. |
| Codex will not start or shows no chat | The program changed, or bld cannot match a lock to one chat | After a Codex update, rerun `bld setup`, then use `bld close NAME` and `bld start NAME` for each running Codex lane. Open the lane with `bld open NAME` and write there |
| A Claude Code lane is missing | It was started before setup, or its hooks are off | Close that agent and start it with `bld start NAME`. Look at the line `Claude Code` in check |
| "bld knows its lanes by the program ..., and that is gone" | Claude Code was removed or installed another way | Install Claude Code, then `bld setup` |
| "bld's hooks are not in ..." | Claude Code uses another settings folder than at setup | `bld setup`, in a terminal with the `CLAUDE_CONFIG_DIR` you use |
| "All hooks are switched off" | `disableAllHooks` is in your Claude Code settings | Take it out of the file that check names |
| A lane replies only after you say yes in its terminal | The narrow allow rule is not set | `bld setup`, and say yes to the rule |
| A lane takes no messages | Check names the lane and the reason | Do what its line says. A message from another lane is kept until this one reads it, if the lane has a lasting name. The agent sees the day it was sent, and after 14 days also that it is old |
| Claude Code says it is signed out (Mac) | The lane was started over ssh, outside the login session | Start lanes with `bld start`, after `bld setup` in the Terminal app |
| "will start by itself after a login" (Mac) | Nobody has logged in on the Mac's own screen since it started | Log in there |
| "bld's own terminal server is not running" (Mac) | It was stopped, or macOS may not let it run in the background | Allow "env" in System Settings > General > Login Items & Extensions, then `bld service start` |
| Check says the Pi Durable agent is down | It was closed, or the computer started again | `bld start`, as check shows |
| Check says the Pi Durable agent runs on a different port | It was started before setup fixed its port | Stop that agent and start it with `bld start` |

## The computer

| You see | Why | What to do |
|---|---|---|
| Everything stops when you log out (Linux) | "Lingering is off" | The `sudo loginctl enable-linger` line that check shows |
| Everything stops after some minutes (Mac) | "This Mac sleeps after ... minutes" | The `sudo pmset` line that check shows. Keep it plugged in and its lid open |
| Lanes are gone after a restart | Lanes do not start again by themselves | `bld start NAME` for each, and waiting messages arrive then. It opens a new chat: `/resume` in it brings the old one back, or run `claude --resume` in its folder. A lane that you started by hand, you start by hand again |
| "These lanes were started from inside the window. They END when it stops or starts again" (on a Mac: "They may END") | A lane that an agent of the window started, or one from before this version, can end when the window restarts. This can happen during setup, `bld phone add`, `bld service start` and `bld service stop`. On a Mac this is rare, because bld's own terminals run apart from the window there, and some of the lanes it names may run on | Say yes when they may end; without your yes nothing ends. Their chats stay. Then run the line that bld shows for each, in a terminal of your own: `bld start NAME`, and `/resume` in a Claude Code brings the old chat back. From then on that lane outlives the window. `bld start` refuses while the restart holds its lock. An agent opened directly inside the window after the last look can still end without a question |
| "bld cannot tell which lanes run in the window" | Claude Code, tmux or the system gave no answer, or a program runs in the window that can be a lane without a name. That can also be a Claude Code without a session, which Claude Code keeps ready for background work: where agents in the window often use `claude --bg`, bld may ask at each restart. A program that the system does not let bld read makes it ask too, except `ssh-agent` and `gpg-agent`, which agents start for their keys. In the first 20 seconds or so after the window has started, it asks Claude Code itself which models there are, and that can make bld ask too | Look yourself whether a lane works that an agent of the window started. Say n and try again a little later, or y when any lane may end. Two limits: bld does not see a Claude Code that has another settings folder (`CLAUDE_CONFIG_DIR`) and also a program file that bld does not know. And a `claude -p` that an agent of the window starts directly with its shell tool counts as the window's own, so it ends without a question |
| "The window is not running" | It stopped, or macOS may not let it run in the background | `bld service start`. If it stops again, look at the log that check names. On a Mac, also allow "env" in System Settings > General > Login Items & Extensions |
| "The window does not ask for a paired device" (Mac) | The job that starts the window lacks one of its two pairing names | `bld setup` |
| "This window opens without a paired device" (Mac) | The window itself said so: its release is older than this bld | Get the newest bld and run `./bld setup` in its folder. If check says it, run `bld service stop` first. Setup, `bld service start` and `bld phone add` stop such a window themselves |
| "The window did not say whether it opens only for a paired device" (Mac) | It is still starting, or it has a fault | Wait a minute and run `bld check` again. If it stays, look at the line about the window |
| "Another program is served on port ... of this computer's name" (Mac) | A browser sends the key that opens bld to every port of a name, so that program receives it too. This is a note, not a fault | Nothing, if you trust that program as much as bld. If not, the `tailscale serve ... off` line that check shows; it takes that program's address away |
| "This is not part of bld, and the window may load it" | An extension was put into the window's own folder. Code in there could answer in your name | Move it away, then `bld service start` |
| Your own Pi Durable extensions are missing in the window | The window loads only the extensions that come with its release. Your projects still have their extensions | Nothing to do |
| "Git does not know your name and email" | Git refuses commits without them, so the work of a Pi Durable agent's helper stays uncommitted | The two git lines that check shows, with your own name and email |
| "Another program uses port ..." | Two programs want the same port | `bld setup`. It offers a free one. If the window's own port changed, run the `tailscale serve` line that check shows once more |
| "bld did not stop the window, because another program could then take its port" (Mac) | The private address could not be taken away first | Do what the line says, for example open the Tailscale app. Then run the same command again |
| "Another program uses port ..., and your private address leads to it", or "... Tailscale does not say whether your private address leads to it" (Mac) | The window ended without taking its address away, or Tailscale gives no answer about it, and another program took its port. It may have the key of your phone | If Tailscale does not say, look first with the line that check shows. If the address leads there, see [below](#another-program-got-the-windows-address-mac) |
| "launchd does not say whether the window runs" (Mac) | macOS gave no answer, so bld does not guess whose port it is | Wait a minute, then `bld check` again |
| "You are the operator of Tailscale here" (Linux) | An operator's programs could pose as your phone, so the window stays closed | `sudo tailscale set --operator=` |
| "Tailscale Funnel shows the window to the whole internet" | Somebody switched Funnel on for this address | The `tailscale serve` line that check shows, at once. It serves the same port inside your Tailscale network only, and there the devices you chose can open bld |
| "Private https is off" | Your Tailscale network has no certificates | Switch on MagicDNS and HTTPS Certificates at <https://login.tailscale.com/admin/dns> |

### Another program got the window's address (Mac)

That program may have the key that opens bld, and it may have put a false page into your phone's browser. Pairing again is not enough. In this order:

1. Take the address away with the `tailscale serve ... off` line that check shows.
2. Take every phone out: `bld phone list`, then `bld phone remove NAME` for each. Any program of your account can take a device out, so that nothing stands in the way of it. Letting one in needs you at a terminal.
3. On each phone, delete the bld app from the Home Screen. Then delete the website data for the name of your Mac; on an iPhone that is in Settings, Apps, Safari, Advanced, Website Data.
4. Run `bld setup` while the other program still runs. It gives the window another port on the Mac. The address on your phone keeps its number, so step 3 matters.
5. Find out what that program is, and end it. Then pair each phone again with `bld phone add`.

**A known limit:** `bld service stop`, a restart by bld and an orderly end take the address away before the port is free. After `kill -9` or a crash nothing can run first. When the window ends by itself, the address also stays if Tailscale refuses to take it away, or if the window needs more than ten seconds to close. It then stays until the window is back, and until then a program on this Mac could take the port. `bld check` names it only while it still has the port. bld also does not find an address that you serve by hand in the foreground, with `tailscale serve` in an open terminal: end that one yourself before you stop the window.

## Other computers

How they join: [several computers](computers.md). The name `spare-box` stands for the other computer, `studio-mac` for the one with the window.

| You see | Why | What to do |
|---|---|---|
| "spare-box does not answer", or "no answer" in the list | It is asleep, switched off, or not in your network. bld cannot know which | Wake it, then `bld check`. Its lanes stay in the list, marked old |
| It takes no ssh | The ssh server is not on | Mac: System Settings > General > Sharing > Remote Login. Linux: install `openssh-server`. That is a full login, on a Mac perhaps from every network it is in |
| ssh does not know it yet | bld never accepts a key for you | Run `ssh spare-box` once yourself and compare the key it shows with the one on that computer |
| Another key came than before | The computer was set up anew, or another one answers under its name | Find out which before you change anything. Do not just accept the new key |
| "Another computer answers under the name spare-box" | What answered did not know the code of your line. bld asks it nothing any more | Look first where that name leads, in `~/.ssh/config` and your network. Only when it leads to the right computer again: `bld computers add spare-box`, and paste the line at spare-box itself, not over ssh |
| "permission denied" | Your key needs a passphrase, and bld cannot type one | In `~/.ssh/config`: `UseKeychain yes` on a Mac, the socket of your agent as `IdentityAgent` on Linux |
| "It has not joined yet" | The line was not pasted there, or its hour is over | `bld computers add spare-box` shows a new one |
| "studio-mac has not come in yet" | The code is over, mistyped or already used. The one that was in before is out since your yes | On the main computer `bld computers add spare-box`, then paste the new line here |
| You can look at its lanes, but not answer | It was not allowed there, or the 30 days are over | Run `bld join` on that computer |
| It has another version of bld | It was not updated with the main computer | There: `git pull && ./bld join` |
| Its clock is wrong, or "Nothing was sent" comes again and again and asks you to set the clocks | The two clocks must agree roughly | Set the clock of both computers. What waits there is kept. But under a clock that is behind, an approval can count after its 24 hours, and under one that is a day ahead an open approval ends: the lane has to ask again |
| "This computer has no window of its own" | It only joined another one | Open the window of that one. For one here too: `bld setup` |

Lost studio-mac? Run `bld leave` here, take every key of it out of `~/.ssh/authorized_keys`, remove it in Tailscale, and restart this computer: that ends the connections it has open.

## Setup and undo

| You see | Why | What to do |
|---|---|---|
| "No project here is called ..." | Setup lists only folders with a `.git`, and only from the places it may look into | Choose a number from the list, or write the folder's full path. To see that path, open a terminal in the folder and run `pwd` |
| "This copy of bld does not name its window's exact version" | The copy is damaged or was changed. bld never takes just the newest window instead | Get bld again from its page, then run `./bld setup` in its folder |
| "... is at work. Two at once could destroy the way back" | `bld setup`, `bld undo`, `bld phone add` and `bld service start` or `stop` change the same things, so only one of them works at a time | Wait until the one that the line names has ended, or end it with Ctrl-C in its terminal. A setup with its page open ends with Finish there. If you cannot reach the terminal of another command, run the `kill` line that is shown. If nothing runs any more, nothing is locked |
| "... cannot keep two commands apart" | Your home folder is on a disk that bld cannot lock, such as a network drive | Use bld as a user whose home folder is on this computer's own disk |
| The page of setup does not open | Your browser was not found, or it runs on another computer | Open the address that the terminal shows. Enter there makes a new one. Or run `./bld setup --terminal` |
| "Setup has ended in the terminal", on the page | Setup is done, was stopped, or another page took over | If the terminal still waits, press Enter there. Else run `bld setup` again: it goes on from what is there |
| "Setup's answers changed meanwhile" | Another setup, or `bld phone add`, saved new answers while this one waited for your yes | Run `bld setup` again. It starts from the new answers |
| "Nothing was written. First correct this" | A settings file cannot be read safely: a name stands there twice, a section has the wrong shape, or it is not valid JSON | Correct the line it names, then run setup again |
| "Claude Code: failed" or setup reports a Pi Durable agent failure | That agent's files could not be written. They were put back; the other agent is set up | Correct what the line names, then run setup again |
| "Only you can do this" | `bld setup`, `undo`, `service`, `join`, `leave`, `phone add`, `answers on` and `off`, `computers add` and `remove` stop in a pipe, when an agent runs them, and in a terminal that an agent opened, also inside tmux when an agent started that tmux. This guards against mistakes. An agent that hides what it is can get past it: one that drops its marks, cuts itself loose from what started it, or works in a sandbox that counts its processes anew. Where Linux hides the processes of other accounts from you (`hidepid`), bld refuses all of these for you too, over ssh and after a text login | Open a new window of your terminal program, outside tmux, and run it there. With hidden processes: open a tmux of your own with `tmux -L mine` and run it in there, or ask the administrator to let you see them. If `bld leave` is refused all the same, this shuts the main computer out at once: `rm ~/.bld/main.word`. What it sent before can still arrive |
| "This computer lets every program act as administrator without a password" | Many cloud computers come this way. Setup goes on, but an agent there could run it as you do | Better: give your user a password for `sudo`, then run setup again |
| "sudo asks for no password here", at `bld phone add` | This would let a new device into the window, and without a password an agent on this computer could do that too | Give your user a password for `sudo`, then `bld phone add` again |
| The lines of a failed download end in "..." or lack a part | bld leaves out what looks like a login or a private key, and rather too much than too little | Usually the first line says enough. To see all of it, run that `git` or `pnpm` yourself |
| "A file changed while the window was installed" | You or a program wrote it in those minutes | Look at the new list, then say yes or no |
| "something else already has this name" | A file or folder of yours is where bld wants to put its own | Move yours away |
| "The window has not closed after 60 seconds" (Mac) | A Pi Durable agent in `~/.bld/project` can look like the window. Nothing was deleted | Close that agent yourself, then run `bld undo` again |
| "These files hold your own newer changes" | A file that bld wrote as a whole, such as its service file, was changed after setup | Keep what you need of it, delete it, then `bld undo` again |
| "its notes of what it changed are gone, empty or lack a part" | `~/.bld/setup.json` is missing or empty, or was made anew after `~/.bld` was moved away. `bld undo` cannot know what to put back, and changes nothing | Do what the lines say, in their order. Take the rules out of Claude Code's settings if you did not write them yourself. On a Mac, bld no longer knows how it slept before: `pmset -g custom` shows the sleep setting as it is now |
| "Is that disk gone for good, or did you delete the folder yourself?" | bld's own folder is empty or not there, but bld is still in other places. A disk that is away looks the same | If the folder belongs on a disk, answer n and connect it. If the command `bld` is gone with the disk: Get bld again, then run `./bld undo` in its folder |
| "Did you remove these yourself?" | Files that setup noted are not there, or no longer hold what bld wrote | Answer y only if you took them out. If they lie on a disk, answer n, connect it, then `bld undo` again |
| "bld has no note that it wrote" | A rule or a port that bld uses is still in that file. You can have written it yourself, so undo leaves it | Take it out yourself if it is not yours |
| "had changed since setup", at the end of undo | You, or a program, changed settings after setup. Undo took out only what bld had added | Nothing. The line names a copy of the file as it was just before; delete it when all is well |
| "Something bld needs is gone" | A file from setup was deleted | `bld setup` |

## The error log

`bld check` says how many errors the last day had. The log is `~/.bld/errors.log`. It holds times, places and kinds of errors, and never the text of a message. If you report a problem, you can add those lines and the output of `bld check`; that output does show your folder names, your private address and the names of your projects.

## When another tool fits better

Choose another tool if you want Windows or an app for your phone without Tailscale. bld does none of these yet.
