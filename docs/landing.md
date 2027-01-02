# Let Pi Durable agents finish their own work

A Pi Durable agent can work on a branch of its own and merge the finished work into your project. bld takes finished branches one at a time, merges each into your current branch, runs your checks and sends a failure back to the agent that made the change.

This works for Pi Durable agents. Claude Code, Codex and Gemini lanes cannot use it.

## What you need

- Git 2.54 or newer, and a project with a branch and at least one commit.
- `bld start NAME --agent ultimate FOLDER`.

Without more settings, finished work is merged on your computer, **without checks**. Nothing is pushed.

## Add your checks

1. In your project, open `.ultimate/settings.json`. bld already keeps the port there. Add `lander` beside it:

   ```json
   {
     "lander": {
       "checks": ["npm test"]
     }
   }
   ```

2. Open the agent's own page on the computer where it runs. `bld check` shows its port: `http://127.0.0.1:PORT`.
3. Press Ctrl+K, or ⌘K on a Mac, and choose **Extensions…**. Under **Project**, choose **Project setup**.

**Do not skip step 3.** Until you choose Project setup, your checks are ignored without a warning, and changes are merged unchecked. Project setup also loads the project's own extensions, agents and skills, so choose it only for a project you trust.

To see that it works, use `"checks": ["exit 1"]` once. The next change must come back as failed.

## Push as well

Add `"push": "origin"` inside `lander`, with the name of your Git remote, to push each merged change there. bld never forces a push. Leave it out to keep everything on your computer.

## What happens when something goes wrong

- **A check fails or files conflict:** your branch stays as it was. The agent gets the error, can repair the change and submit it again.
- **The agent's server stops halfway:** it continues after the restart. The change is merged once.
- **Work that was not submitted** stays on its own branch.

## What it does not do

It does not publish or deploy your project, check that it is live, or ask another person to review a change. To take a merged change back, use `git revert`.
