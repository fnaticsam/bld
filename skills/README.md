# Starter skills

Three skills that come with bld. Each is a plain folder that Claude Code, Codex and Pi Durable agents can read.

| Skill | What it does | Where it comes from | Licence |
|---|---|---|---|
| [Grill Me](grill-me/SKILL.md) | Asks you the few questions that decide a build, before work starts | Written for bld. Asking in rounds follows the ["grilling" skill](https://github.com/mattpocock/skills) by Matt Pocock | [MIT](grill-me/LICENSE) |
| [Quiet UI](quiet-ui/SKILL.md) | Makes screens calmer, without losing their charts, colour or character | Copy of [quiet-ui](https://github.com/fnaticsam/quiet-ui), commit `75df1fe` | [MIT](quiet-ui/LICENSE) |
| [Feedback](proto-feedback-kit/skills/proto-feedback/SKILL.md) | Pins comments on a clickable prototype, and turns them into its next version | Copy of [proto-feedback-kit](https://github.com/fnaticsam/proto-feedback-kit), commit `03e84fb` | [MIT](proto-feedback-kit/LICENSE) |

## Good to know

- **Feedback needs its whole folder.** The skill is in `proto-feedback-kit/skills/proto-feedback/` and uses files two folders up. Link it, do not copy it out. `bld setup` does that for you. On its own it would download the kit from GitHub.
- **Feedback needs Node 22 or newer,** and a place to publish: a claude.ai Artifact, or your own static site with Supabase.
- **Grill Me** uses the question card in Pi Durable agents and `bld ask` in other bld lanes. Without either, it asks in the terminal.

## What differs from the public copies

- Quiet UI: nothing.
- Feedback: `.github`, `AGENTS.md` and `CLAUDE.md` are left out, because they are only for work on that repository. One sentence about the author is gone from its README. Its own `tests` are left out too, so `npm test` and `npm run e2e` work only in the public copy. The skill itself does not need them. It asks you before it downloads or installs anything, and runs its preview in a copy.
