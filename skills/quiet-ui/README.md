# Quiet UI

A skill for Claude Code and Codex that makes screens calmer and tighter: less text, labelling and chrome, without losing the charts, colour, motion and character that make a product feel good.

Your project's own design system still decides tokens and components. Quiet UI decides how much a screen carries.

## Install

```sh
git clone https://github.com/fnaticsam/quiet-ui.git
ln -s "$PWD/quiet-ui" ~/.claude/skills/quiet-ui   # Claude Code
ln -s "$PWD/quiet-ui" ~/.codex/skills/quiet-ui    # Codex
```

Start a new session and ask for a design review, UI audit or redesign "with quiet-ui".

## What is in it

- `SKILL.md`: the method and the rules.
- `references/hierarchy-type.md`: hierarchy, type, spacing and depth.
- `references/motion.md`: motion and haptics.
- `references/liquid-glass.md`: Liquid Glass and glass-style controls.
- `references/house-taste.md`: habits for a new app, or where the design system is silent.

For whole-app audits it pairs well with the [proto-feedback kit](https://github.com/fnaticsam/proto-feedback-kit), which publishes clickable prototypes that people can comment on.
