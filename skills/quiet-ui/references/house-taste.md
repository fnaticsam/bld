# House taste

Load only for a new app, or a screen where the design system is silent. Transferable habits from one of our own prototypes, not its look.

## Ground and text
- The lightest text tier is for chevrons, separators and disabled only, never information.
- Cards lift off the ground by a small lightness step, using the app's own tokens, not heavy shadows.
- Every page and sheet sits on the same ground; mixed grounds look unfinished. Re-check greys against that ground, not white.

## Space and controls
- Inset list hairlines to the text column, not the screen edge; control outlines are an inset hairline, not a border.
- Controls can be drawn small but get 44 pt hit areas.
- Web uses the phone's tokens, type, radii and icons, roomier rather than denser. Scroll content pads clear of floating bars.
- Focus rings for keyboard only (`:focus-visible`).

## Imagery and patterns
- On photo-led screens, photos lead and words sit below; only small controls sit on a photo. Shade the top of a photo hero under the status bar.
- Art-direct photos: real, licensed, consistent warmth, fewer great over many weak. A missing photo is a soft tinted gradient, never a grey box.
- Sticky bottom bar: context on the left, one verb on the right, one quiet line under it saying what happens next.
- Offer Undo instead of a confirm dialog. Long content shows a few lines and "Show all".
- The same object looks the same on every screen: reuse one row or card pattern.
- Empty: the app's own mark, not stock art, a title, at most one line, one action. Loading: skeletons shaped like the content.
- One wording per idea and one format per figure, on phone and web.

## Process
- Pick golden screens first and review every screen against them by rendering it, naming each mismatch.
- Benchmark the best app in the category and write down what to take and what to avoid.
- No dead taps (check with a script) and believable fictional seed data.

## Where the design system is silent
Raise these as open questions, never as fixes:
- Colour: one action colour and at most one accent per screen (category and series colours aside); neutrals and shadows tinted from the brand hue; a soft partner for each strong colour's selected state; named state tokens (press, soft, strong hairline).
- Type and shape: title and hero weights, link style, where uppercase is allowed, per-size tracking on the web, a few radii each with a job, and one icon set (emoji or not).
