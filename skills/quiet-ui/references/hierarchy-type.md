# Hierarchy and type

Load only when the type scale, spacing scale, hierarchy or contrast is under review. [RUI] marks claims at chapter-title level; [MB] is a secondary summary of Refactoring UI, paraphrase rather than the authors' words.

## Hierarchy
- Size isn't the only lever [RUI]: use weight and colour first, and soften supporting text rather than shrinking it. [MB]
- Two or three text colours and two weights (400-500 body, 600-700 emphasis). Avoid Ultralight, Thin and Light for UI text. [MB][HIG-T]
- If the hero can't get louder, quieten what competes with it. [MB]
- When the value is the point, its label is small and quiet; on spec pages people scan labels, so labels lead there. [MB]
- Visual hierarchy isn't document hierarchy: an app's h1 can read as a quiet label, and stays in the markup. [MB]
- Balance weight: soften a solid icon beside text; a 1px border that's too faint becomes 2px rather than darker. [MB]
- Buttons follow hierarchy, not semantics: primary solid, secondary outline or soft fill, tertiary a link. Destructive is prominent and red only when it is the main action; the design system's button variants decide the look. [MB]
- Headings: three levels at most, two is better; emphasise with space and the smallest size step that shows. [BT-head]
- Bold or italic, never both, as little as possible; in sans serif skip italic. [BT-bi]
- Keep to few typefaces; mixing many obscures the hierarchy. [HIG-T]

## Scales and spacing
- When proposing additions to the design system, as an open question: fixed scales to pick from [RUI] (size, weight, line height, colour, spacing, radius, shadow); a hand-made type scale in px or rem, never em; spacing steps at least about 25% apart. [MB]
- Start with too much space [RUI], then take it away. You needn't fill the screen [RUI]: give content a max width. [MB]
- Big type shrinks faster than small on phones; don't scale everything by one ratio or tie button padding to font size. [MB]

## Text
- Leading falls as size rises and grows with line length; body text 120-145% of its size. [MB][BT-ls]
- Three or more lines never get tight leading, even in a short row. [HIG-T]
- Web body text 15-25 px. [BT-ps] iOS default 17 pt (minimum 11); macOS 13 pt (minimum 10). [HIG-T]
- Left-align anything over two or three lines; right-align numeric columns. [MB][BT-sum]
- Lowercase needs no letter-spacing. Caps get 5-12% extra (0.05-0.12em) and stay under a line. [BT-lsp][BT-caps]
- Large display type may tighten; never widen a headline face to use it small. [MB]
- Apple's system font tracks itself per size; design-tool mock-ups may need it set by hand. [HIG-T]

## Colour and contrast
- Text 4.5:1; large text (18 pt, or 14 pt bold) 3:1; ratios never round up. [WCAG-143]
- Meaningful non-text (control edges, states, chart marks) 3:1 against neighbours; decorative dividers are exempt. [WCAG-1411]
- Survive 200% text and user spacing overrides (line height 1.5x, paragraphs 2x, letters 0.12x). Targets at least 24x24 CSS px. [WCAG-144][WCAG-1412][WCAG-258]
- No grey text on a coloured ground [RUI]: use the ground's hue nearer its lightness, or flip to dark coloured text on a light tint. [MB]
- Proposing a palette, as an open question: more shades than you think [RUI], about nine per colour, picked by eye in HSL, more saturated at the light and dark ends; greys may lean warm or cool, never true black. [MB]

## Depth
- Light from above [RUI]: a raised element gets a small dark shadow offset down. [MB] Shadow size means elevation [RUI]: buttons small, dropdowns medium, modals large; use few. [MB]
- Two-part shadows [RUI] at low alpha: a large soft one plus a tight edge one that fades as the element rises. Bigger while dragged, smaller when pressed. [MB]
- Fewer borders [RUI]: separate with a shadow, a background shift or space. A hairline ring beside a card's soft shadow keeps its edge crisp.
- An image that blends into the UI gets an inset shadow or translucent inner edge, not a border. [MB]

## Apple text and icons
- Use the built-in text styles so Dynamic Type works; custom fonts must support Dynamic Type and Bold Text. macOS has no Dynamic Type. [HIG-T]
- Not everything grows (tab titles don't); keep the hierarchy and the primary content on top at every size. [HIG-T]
- At large sizes, truncate as little as possible and stack side-by-side layouts. [HIG-T]
- Grow meaningful icons with the text and match symbol weight to it. Don't scale small icons up or big ones down. [HIG-T][MB]
- Text on photos needs steady contrast: an overlay, lower image contrast, colourising, or a wide soft shadow. [MB]

## Sources
- [RUI] https://www.refactoringui.com/ (chapter titles) · [MB] https://maibuith.com/notes/refactoring-ui
- [BT-*] Butterick, Practical Typography: https://practicaltypography.com/ (summary-of-key-rules, line-spacing, point-size, letterspacing, all-caps, bold-or-italic, headings .html)
- [HIG-T] https://developer.apple.com/design/human-interface-guidelines/typography
- [WCAG-*] https://www.w3.org/WAI/WCAG22/Understanding/ (contrast-minimum, non-text-contrast, text-spacing, resize-text, target-size-minimum .html)
