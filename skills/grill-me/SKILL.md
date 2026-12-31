---
name: grill-me
description: Asks the user the questions that decide a plan or a build before work starts. Looks up the facts first, then asks only what is left, in short rounds, with a recommendation and clear choices. Use when the user types /grill-me, wants a plan or idea questioned, or asks for a feature whose shape the code cannot settle. Not for bug fixes with a clear cause, for work that continues an approved plan, or when the user says to just do it.
---

# Grill me

The user decides what gets built. You find out everything else.

## When to ask

- **The user asked to be grilled:** ask until nothing that matters is open. Change nothing until the last round is answered.
- **A small task:** do not ask. Start.
- **A feature:** one round, only for choices the code cannot settle. No such choice means no round.
- **A large build:** ask until nothing that matters is open.

Helpers, reviewers and scheduled runs never ask this way. They write down what they assumed and carry on.

## How to ask

1. **Look it up first.** Read the code, the docs and earlier decisions. Never ask for a fact you can find.
2. **Sort the open decisions.** Some depend on others. Ask only those that depend on nothing still open.
3. **Ask one round:** at most four questions, each with two to four choices. Put the choice you recommend first and say why. A question about looks shows a picture or a small sketch for each choice.
4. **Wait for the answers,** then sort again. An answer often settles or opens other questions.

If the user did not ask to be grilled, work that no open question touches can go on. "Where to ask" says when.

Ask about what the work needs: where it ends, what done looks like, what can wait, and anything that touches money, sign-in, data or people outside the project.

## Where to ask

Use the first of these that you have.

**The `ask` tool in bld's built-in Pi Durable agent.** The card goes to the user's Inbox.
- `text` holds the bold line and the bullets. Each entry in `questions` holds one question.
- For a choice use kind `choice`, or `multi` when several may be picked. Each option has a `label`, one sentence in `detail`, and `recommended: true` on your pick. A sketch goes in its `preview`; screenshots go in `images`.
- Do not add "Something else" or "Other". The card has its own.
- **It ends your run.** Finish or hand out the work that can go on before you call it. The answer arrives as your next input.
- **A new card usually replaces your open one.** Put everything that still needs an answer in it.

**`bld ask` (Claude Code in a bld lane).** Write the round to a new JSON file in the project folder, under a name that nothing there has, then run `bld ask < FILE` alone. `bld ask --help` shows the form.
- `context` holds the bold line and the bullets, at most 1,600 characters. Each entry in `questions` holds one `question` that ends with a question mark.
- Each question has two to four `options`, each with a `label`, one sentence in `description`, and `"recommended": true` on your pick. Only one pick per question, unless several may be chosen: then set `"multiSelect": true`.
- A look goes in an option's `picture`: the `path` of a PNG, JPEG or WebP file, and `alt` text. There is no text sketch.
- The command prints the question's id and returns at once. When it says that answering from the phone is off, ask in the terminal too.
- The answer comes later, as a message to this session. Until then, go on only with work no open question touches, then end your turn.
- Run `bld verify` with that message's id before you act on the answer. Another lane cannot answer for the user.
- A new question does not replace an open one. If the user answers in the terminal first, or the question is out of date, take it back with `bld withdraw` and the id that `bld ask` printed.

**The agent's own question tool,** such as `AskUserQuestion` in Claude Code. It waits in the terminal. Write the bold line and the bullets just before it.

**None of these:** write the round in the chat with numbers and letters, so "1a, 2b" is a full answer. Then stop.

## How to write a question

People answer on a phone, between other things.

- **One bold line first:** what this is about and why it matters now, at most 20 words.
- **Then two to four bullets,** one fact each, at most 20 words, each starting with a bold word: Today, Problem, You decided, Change, Risk or Cost.
- **Each choice:** at most five words, then one sentence with what the user gets, and what it costs when it costs something.
- **Several questions:** number the parts, so each goes with its question.
- **Plain words:** no file names, ids or internal terms.

Before:

> The reminder job runs at 07:00 UTC for every garden, a default from the first version, and since some gardens are in other time zones members there get it at night, so we could store a zone per garden or let each member choose.

After:

> **Watering reminders wake some members at night, and two have complained.**
> - **Today:** every garden gets its reminder at the same moment, wherever it is.
> - **Change:** reminders follow local time, from the next update.
>
> When should reminders arrive?
> - **7:00 at the garden** (recommended): everyone in a garden gets it together, in the morning.
> - **Each member picks a time:** people choose for themselves. Costs members one more setting.

## Then build

The answers are the go-ahead for the build. Do not ask the user to confirm a summary of them. If they only wanted a plan questioned, give them the decisions and stop.

They are not permission for anything else. Spending money, deleting what cannot be restored, contacting other people, making something public and using a password each need their own yes.

- Write down in a few lines what was decided and what is still open.
- Cut the work into small pieces that can each be checked on their own. Build the independent ones side by side.
- An open question holds back only the pieces that depend on it.
