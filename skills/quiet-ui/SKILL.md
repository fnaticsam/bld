---
name: quiet-ui
description: Use for every design review, UI/UX audit, redesign or new screen, especially one that feels wordy, boxy, over-labelled or loosely laid out, to make it calmer and tighter without losing its charts, colour, motion, depth or character.
---

# Quiet UI

Cut what competes with the content; keep what makes the product feel good. The project's design system (spec, tokens, components, lint and pre-commit rules) decides tokens, components and anything it explicitly requires; this skill decides how much text, labelling and chrome a screen carries and how it sits on the grid. If a cut would break a design-system rule, keep the element and note it. Use only existing tokens and components.

For a small fix, apply only The test and Failure modes to what you touch; don't widen scope.

## The loop

1. **Look** at the rendered page, desktop and phone. If you can't, read the components and mark the plan unverified.
2. **List** every Protect item on screen, one thing to sharpen (a takeaway title, exceptions first), then the cuts. Ask before cutting anything the owner or spec decided (when working unattended, list it as an open question instead).
3. **Change in place.** Prefer a prop at the call site; change a shared component only if every page using it gains. Shorten generated text at its prompt.
4. **Compare** before and after, at each width and theme the app ships and one empty state: no taller, answer readable in five seconds, words counted, edges and gaps lined up.
5. **Stop for approval.** Until the owner approves, change one or two pages only. For a whole-app audit, draw now-vs-quiet pairs of every page as one clickable prototype in the [proto-feedback kit](https://github.com/fnaticsam/proto-feedback-kit) (sample figures only); once approved, build those pages exactly as drawn. Approval covers the design, not the checks: pages still go through tests, build and a design review before they merge. Any departure from the drawing goes back to the owner.

## The thinking

- **One job per screen.** The answer gets the most size and contrast. On a list, the answer is the exceptions, sorted first. Dense working screens keep their data; quiet the chrome.
- **Show, don't label.** A bar with a "usual" marker beats a sentence; "12 left" beats "In stock: 12". Never invent a figure, delta or baseline.
- **Detail on request.** Link to an existing view, closed by default. Nothing needed to act hides behind an icon or hover.
- **Space over boxes.** A box inside a box goes; a card holding one thing stays.
- **Emphasis is a budget** for the answer, the main action and the exception. Brand, category and series colours are not emphasis; leave them. Status colour gets a sign or word.
- **Motion.** Keep existing motion. New motion is brief feedback from where the change happened.

## Layout

A calm screen is a tidy one. Re-gridding is allowed: move, resize and regroup existing components with existing tokens.

- **One grid, shared edges.** Use the design system's columns and margins. Every block starts and ends on them, so a column has one left edge and one right edge: text, inputs, chips, links and full-width buttons all meet it. Align a text button by its letters, not its padding.
- **Rows fill or group.** Controls in a row share its width (equal columns, or one fixed and one flexible). A row never stops short beside a row that reaches the edge, and nothing floats alone at the far end.
- **Modifiers touch what they modify.** A step ("+1 kg"), unit, clear or suggestion sits inside or against its control, not across a gap.
- **Spacing shows grouping.** Only the system's spacing steps. Tight within a group, wider between groups, widest between sections; the same relationship gets the same gap everywhere.
- **Type sets the rhythm.** Few sizes and weights from the scale; a size change marks a level, not decoration. Text across a row shares a baseline (a number and its unit, a label and its value). Comparable numbers use tabular figures. An entered value sits where typing starts, without dead space in the field.
- **Titles get room.** Status beside a title (set dots, badges) moves below it when the title could wrap. Headings wrap balanced, never leaving one word alone. Body text runs about 45–75 characters a line.
- **Actions have a home.** On a phone the main action sits where the thumb is: pinned to the bottom, or directly under what it completes. Secondary actions form one aligned group. Spare space gathers at the bottom or between sections, never as holes.

## The test

What would the user lose without it?
- Nothing: cut it.
- A fact shown elsewhere: cut the weaker text, never the chart.
- A direction (control labels, error fixes, next steps, irreversible consequences): keep one line.
- A qualifier that changes a number (estimate, partial, stale, excluded): keep a short tag beside it.
- Anything in Protect: keep it. If unsure, shrink rather than cut.

## Usually cut

- Explainers of rules, method or sources, unless that's the page's job.
- Labels and captions that repeat the value or a self-evident chart.
- A figure printed twice; helper text and tooltips echoing the label.
- The same caveat or timestamp on every card: say it once.
- Banners and badges for anything that isn't an exception.
- "Please", "you can", apologies. Buttons are verbs.
- Long empty states: say what's missing, link the fix.

Accessible names stay.

## Protect

Hero figures, charts with axes and legends, colour, motion, depth, logos, icons, imagery, the product's voice and small delights. Legal, medical, tax and regulatory notices.

## Failure modes

- **Flattening:** stripping shadows, tints, colour or motion.
- **Redrawing:** a new kit, new components or another app's look. Re-gridding existing components is not redrawing.
- **Loose layout:** ragged edges, a lone chip at the far side, uneven gaps or padding that pushes text off its edge.
- **Pure subtraction:** less on screen, no faster answer.
- **Going wide:** building many pages before one is approved.

## References

Load one only when its trigger holds, never up front. Each app keeps its own design system and personality; no reference overrides the project's design system or Protect.
- `references/liquid-glass.md`: the app ships or adds Liquid Glass or glass-style floating controls (iOS or macOS 26+, Expo glass, or a glass token or material in a web app).
- `references/house-taste.md`: a new app, or a screen where the design system is silent.
- `references/hierarchy-type.md`: the type scale, spacing scale, hierarchy or contrast is under review.
- `references/motion.md`: adding or reviewing motion.
