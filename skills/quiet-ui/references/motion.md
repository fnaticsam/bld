# Motion

Load only when adding or reviewing motion. Emil Kowalski's [EK-*] values are his house style, not standards.

## Decide first
- Decide in this order: frequency, purpose, easing, duration. [EK-skill]
- New motion: the more often people see it, the less it moves; frequent interactions get little or none, rare moments may delight. Never animate keyboard-initiated actions. [HIG-Mo][EK-need]
- New motion: functional data moves little or not at all; springs and flourishes are for gestures and play. [EK-gvg]
- Motion is never the only carrier of information. [HIG-Mo]

## Response
- Never make people wait for an animation; let them cancel or redirect it mid-flight. [HIG-Mo][803]
- Highlight on touch-down, confirm on touch-up, cancel by dragging off. [803]
- Content tracks the finger 1:1; recognise competing gestures together and drop the losers once intent is clear. [803]
- At release, hand the gesture's velocity to the animation and project where a throw would land, not the nearest snap point. [803][WWDC23]
- Dismiss on distance or velocity, so a short flick works. [EK-toast][EK-drawer]
- Past a limit, resist progressively (rubber band); never stop dead. Ignore extra touches mid-drag. [803][EK-drawer]

## Springs
- Springs keep their velocity when retargeted, so interruptions stay smooth. [WWDC23]
- Tune by duration (perceptual) and bounce. Bounce 0 is the versatile default; about 0.15 is brisker; above about 0.4 is exaggerated for UI. [WWDC23]
- Add bounce only when a gesture carried momentum or ends the interaction; a spring needn't bounce. [WWDC23][803]

## Timing and easing
- Keep UI animation under about 300 ms; 180 ms feels quicker than 400 ms. [EK-tips]
- Entering and leaving: ease-out. Moving on screen: ease-in-out. Avoid ease-in; linear only for constant motion. Built-in CSS curves are usually too weak. [EK-tips][EK-gvg]
- One easing curve and a few named durations for the whole app; exits faster than entrances.[EK-skill]
- Stagger lists lightly and never block input while it plays. [EK-skill][HIG-Mo]

## Origin and space
- What arrives along a path leaves along it. Popovers and menus scale from their trigger (`transform-origin`); modals stay centred. [HIG-Mo][EK-tips]
- Never animate from scale(0): start near 0.9-0.95 with opacity. Press scale about 0.97. [EK-tips]

## Performance
- Animate only transform and opacity; name properties, never `transition: all`. `will-change` only for a measured problem. [web.dev][EK-perf]
- Set transforms on the element, not through a CSS variable on a parent. [EK-drawer]
- No state update per frame in a drag: refs or motion values on the web, shared values in React Native. [EK-perf][EK-expo]
- Judge feel on a real device in a release build; review details in slow motion. [EK-expo][EK-gvg]

## Haptics
- Pair a haptic with its visual, matching intensity and sharpness; keep it consistent, short, sparing and optional, using system patterns by meaning (notification, impact, selection). [HIG-H]

## Reduced motion
- Decorative motion stops. Meaningful motion becomes a dissolve, highlight fade or colour shift, never nothing. [ASC-RM]
- Most at risk: parallax and depth, animated blur, multi-axis or spinning motion, large scaling or panning, auto-advancing carousels. Give ongoing motion a stop control. [ASC-RM][MDN]
- Drop movement and scale; keep opacity and colour changes. [EK-skill][Motion]

## Platform mapping
| | Springs and gestures | Reduced motion |
|---|---|---|
| SwiftUI | `withAnimation` (a spring by default), `.smooth`, `.snappy`, `.bouncy`, `.spring(duration:bounce:)`; gestures pass velocity on automatically [WWDC23][SDK] | `accessibilityReduceMotion` environment value [SDK] |
| Expo / RN | Reanimated `withSpring` with `duration`, `dampingRatio`, `velocity`; shared values, `useAnimatedStyle`, `Gesture.Pan()`; `expo-haptics` [Rea][EK-expo] | `useReducedMotion()`, `ReduceMotion.System`; screen transitions `animation: 'fade'` [EK-expo] |
| Web | Transitions (interruptible) for toggles and toasts, keyframes only for fixed sequences, `@starting-style` for entry; hover only under `(hover: hover) and (pointer: fine)` [EK-toast][EK-skill] | `@media (prefers-reduced-motion: reduce)`; Motion `<MotionConfig reducedMotion="user">` [MDN][Motion] |

## Sources
- [803] https://developer.apple.com/videos/play/wwdc2018/803/ · [WWDC23] https://developer.apple.com/videos/play/wwdc2023/10158/
- [HIG-Mo] https://developer.apple.com/design/human-interface-guidelines/motion · [HIG-H] https://developer.apple.com/design/human-interface-guidelines/playing-haptics · [ASC-RM] https://developer.apple.com/help/app-store-connect/manage-app-accessibility/reduced-motion-evaluation-criteria
- [EK-tips] https://emilkowal.ski/ui/7-practical-animation-tips · [EK-gvg] https://emilkowal.ski/ui/good-vs-great-animations · [EK-need] https://emilkowal.ski/ui/you-dont-need-animations · [EK-toast] https://emilkowal.ski/ui/building-a-toast-component · [EK-drawer] https://emilkowal.ski/ui/building-a-drawer-component
- [EK-skill] [EK-expo] [EK-perf] https://github.com/emilkowalski/skills (emil-design-eng, animate-expo, animation-performance)
- [MDN] https://developer.mozilla.org/en-US/docs/Web/CSS/@media/prefers-reduced-motion · [Motion] https://motion.dev/docs/react-accessibility · [web.dev] https://web.dev/articles/animations-guide · [Rea] https://docs.swmansion.com/react-native-reanimated/docs/animations/withSpring/ · [SDK] Xcode 26.6 SwiftUI headers
