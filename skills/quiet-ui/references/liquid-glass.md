# Liquid Glass

Load only when the app ships or adds Liquid Glass or glass-style floating controls: iOS or macOS 26+, Expo glass, or a glass token or material in a web app. [practice] marks our own practice, not an Apple rule.

## Layers
- Glass is a lensing material: it bends and concentrates light rather than scattering it like blur, and adapts to what is behind it. [219]
- Glass lives only on the navigation and control layer floating above content. Never on content: rows, tables, cards, text. [219]
- Never glass on glass. [219] Neighbouring glass shares one container: glass can't sample other glass. [323]
- Use it sparingly. [310] Remove extra backgrounds or darkening behind bar items; they fight the effect. [323]
- Hierarchy comes from layout and grouping, not decoration. [356]

## Variants and colour
- Two variants, regular and clear; never mix them. Regular adapts to stay legible: use it by default. [219][HIG-M]
- Clear only when all three hold: media-rich content behind, a dimming layer won't hurt it, and what sits on top is bold and bright. [219]
- Over bright content, put a dimming layer of about 35% under clear glass. [HIG-M]
- Avoid quaternary label colour on thin and ultra-thin materials. [HIG-M]
- Tint only primary elements and actions, to convey meaning (a call to action, the next step), never for effect. [219][323]
- Brand colour goes in the content layer, not the glass. [219] A toolbar's primary action sits apart and is tinted. [356]
- System colours were retuned for glass in light, dark and increased contrast; prefer them over hard-coded values. [356]

## Shape
- Three shape types: fixed, capsule, concentric (radii and margins share a centre with their container). [356]
- Phone: capsules with an edge margin. iPad and Mac: concentric to the window edge. Default glass shape is a capsule. [356][323]
- macOS: mini to medium controls stay rounded rectangles, large and extra-large become capsules; toolbar windows get a larger corner radius. [310]

## Components
- Tab bar (iPhone) floats and can minimise on scroll; the bottom accessory holds app-wide items, never screen-specific actions. [323][356]
- Toolbars: group by function and frequency; never mix symbols and text in one group; non-interactive items come off the glass. [356][310]
- Scroll edge effect replaces hard dividers and bar backgrounds: it blurs and fades content under controls. One per view; soft by default, hard mainly on macOS. [356][HIG-M]
- Content runs edge to edge under bars; sidebars are inset floating glass with content extended beneath. [323][356]
- Sheets: partial-height sheets are inset glass on iOS 26, grow more opaque as they expand, and morph from the button that opened them. [323][356]
- Menus and action sheets spring from the control that triggered them; menus use icons for key actions. [356][310]
- Modal interruptions: glass plus a dimming layer. [356] Buttons: glass and glass prominent, capsule by default. [323]
- Custom glass controls on iOS are interactive so they react to touch. [323]

## Accessibility and legibility
- Reduce Transparency makes glass frostier; Increase Contrast turns it near black or white with a contrasting border; Reduce Motion lowers intensity and drops elastic behaviour. Custom glass must do the same. [219]
- iOS 27 lets people set glass from ultra clear to fully tinted: check the screen at both ends. [149076]
- iOS and macOS 27 add a darkened edge and brighter specular highlights, and apps already on system glass get them without recompiling: don't draw your own edges. [WWDC26-102]
- Text contrast 4.5:1 up to 17 pt, 3:1 at 18 pt or bold. Controls at least 28x28 pt (20x20 macOS); custom text at least 11 pt (10 macOS). [HIG-A]
- Check every bar over the brightest and busiest content the screen can show. [practice]

## Implementation (names checked in the Xcode 26.6 SDK headers [SDK] or WWDC25 code)
| Need | SwiftUI | UIKit / AppKit |
|---|---|---|
| Surface | `.glassEffect(_:in:)`; `Glass.regular`, `.clear`, `.identity`; `.tint()`, `.interactive()` | `UIGlassEffect` / `NSGlassEffectView` |
| Group, morph | `GlassEffectContainer`, `glassEffectID(_:in:)`, `glassEffectUnion(id:namespace:)`, `glassEffectTransition` | `UIGlassContainerEffect` / `NSGlassEffectContainerView` |
| Buttons | `.buttonStyle(.glass)`, `.glassProminent` | AppKit `tintProminence` (default button gets the most prominent tint) |
| Toolbars | `ToolbarSpacer(.fixed)`, `sharedBackgroundVisibility(.hidden)`, `.badge()` | AppKit `isBordered = false`, `NSToolbarItemGroup`, `NSItemBadge` |
| Tabs, search | `tabBarMinimizeBehavior(.onScrollDown)`, `tabViewBottomAccessory`, `Tab(role: .search)`, `searchToolbarBehavior(.minimize)` | |
| Edges | `scrollEdgeEffectStyle`, `scrollEdgeEffectHidden`, `backgroundExtensionEffect()` | AppKit `automaticallyAdjustsSafeAreaInsets`; drop `NSVisualEffectView` used for the old sidebar material |
| Shape | `ConcentricRectangle`; default capsule | AppKit `borderShape`, `prefersCompactControlSizeMetrics` |
| Sheet morph | `matchedTransitionSource`, `navigationTransition(.zoom(sourceID:in:))` | |
| Settings | `accessibilityReduceTransparency`, `accessibilityReduceMotion`, `colorSchemeContrast` | |
- `UIDesignRequiresCompatibility` opts out only until the app links against the iOS 27 SDK. [F-832543]
- Expo: `expo-glass-effect` `GlassView` (`glassEffectStyle` 'regular' by default, or 'clear' or 'none'; `isInteractive` false by default) and `GlassContainer` (`spacing`). [Expo-GE]
- Expo: gate on `isLiquidGlassAvailable()` and the reduce-transparency setting (it can be true while settings limit glass); `isGlassEffectAPIAvailable()` avoids crashes on some iOS 26 betas. [Expo-GE]
- Expo: no opacity below 1 on `GlassView` or its parents; fade a wrapper and set `glassEffectStyle` to 'none'. Android and older iOS get a plain view, so style that fallback from the app's tokens. [Expo-GE]
- Expo tabs: native tabs give the system glass tab bar: `expo-router/unstable-native-tabs` on SDK 54-57, `expo-router/native-tabs` on 58+; BottomAccessory needs 55+; `backgroundColor` and `blurEffect` affect only iOS 18 and earlier; no nested native tabs; FlatList gets no scroll-to-top or minimise-on-scroll; Android allows 5 tabs. [Expo-NT]
- RN alternative: `@callstack/liquid-glass` (RN 0.80+, Xcode 26+, not in Expo Go): `LiquidGlassView`, `LiquidGlassContainerView`, `isLiquidGlassSupported`; plain view below iOS 26; text stops auto-adapting at 65 tall or more. [CS]
- Web is an approximation [practice]: `backdrop-filter` blur and saturation over a translucent fill, a thin bright rim and a soft shadow, on the floating layer only. Tune against the app's own ground; there are no verified shared numbers.
- Web fallbacks [practice]: an opaque surface plus hairline under `@supports not (backdrop-filter: blur(1px))` and `prefers-reduced-transparency: reduce`; opaque with a contrasting border under `prefers-contrast: more`; no morph or stretch under `prefers-reduced-motion: reduce`.
- Web cost [practice]: every blurred layer repaints what scrolls beneath it. Keep few on screen and test scrolling on a mid-range phone.
- Don't fake it [practice] over a flat, empty ground (it reads as a grey box), over dense data or text, or where the fallback can't be tested: use the solid surface.

## Keep the app's personality [practice]
- Glass changes only the material of bars and controls, the fact that they float, and their behaviour (morph, minimise, scroll edge); never the app's colours, type, imagery, icons, voice or marks.
- Each app sets its own glass tint and thickness in its own design system. If it has no glass token, raise it as an open question; never hard-code one or borrow another app's recipe.
- Write a glass budget that lists every place glass may appear; nowhere else.
- On the web, nav bars are transparent at rest and turn to glass once content scrolls under them. Never take a glass tint from a photo.

## Sources
- [219] https://developer.apple.com/videos/play/wwdc2025/219/ · [323] https://developer.apple.com/videos/play/wwdc2025/323/
- [356] https://developer.apple.com/videos/play/wwdc2025/356/ · [310] https://developer.apple.com/videos/play/wwdc2025/310/
- [HIG-M] https://developer.apple.com/design/human-interface-guidelines/materials · [HIG-A] https://developer.apple.com/design/human-interface-guidelines/accessibility
- [WWDC26-102] https://developer.apple.com/videos/play/wwdc2026/102/ · [149076] https://support.apple.com/en-us/149076
- [F-832543] https://developer.apple.com/forums/thread/832543 · [CS] https://github.com/callstack/liquid-glass
- [Expo-GE] https://docs.expo.dev/versions/latest/sdk/glass-effect/ · [Expo-NT] https://docs.expo.dev/router/advanced/native-tabs/
- [SDK] Xcode 26.6 iOS SDK: SwiftUI, SwiftUICore, UIKit and AppKit headers, checked 29 Oct 2026.
