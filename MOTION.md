# MOTION.md: how Alfred moves

Written from Alfred's existing site and app (no reference frames were given). Where the code does not say, it reads ASK ME.

## 1. Colours
| Hex | Role |
|---|---|
| #0D1726 | ground: splash and site hero background (night) |
| #15233A | surface: raised panels on night |
| #03070C | app ground (fog), the app behind the splash |
| #EAF3FC | ink on night |
| #9CC2E2 → #F4FAFF | metal: the mark's silver, a vertical gradient |
| #4FD8FF | accent: lens cyan, Alfred's presence (light, glow, particles) |
| #F4C430 | second accent: amber, only for the decision (the knob, CTAs) |
| #7FA8C4 | muted text on night |

## 2. Type
- Unbounded 600 for the wordmark and display lines, tight tracking (-0.02 to -0.035em).
- Vazirmatn for body text, 15-18px in the app, never under 12px.

## 3. Timing
- Splash: one orchestrated entrance, about 1.6 s of movement, then hold until the app is ready (at least 1.9 s in all), fade out in 0.45 s.
- Things arrive with ease-out (cubic-bezier(.4,0,.2,1)) and the one "decision" moment (the amber knob) with a small spring overshoot.
- Stagger by about 0.04-0.08 s, never everything at once.

## 4. How things move
- 60 fps, smooth (not stepped). Light behaves like light: it spills, glows and fades; metal catches one glint.
- One object changing shape beats a fade from one picture to another.
- Something small stays alive in the hold: a breathing glow. In the app itself (chat, lock screen, launch logo) never drifting dots or particles: the user had them removed (2026-12-30).

## 5. Texture and finish
Deep night gradients, soft cyan glow, no grain. Metal is clean, with one specular highlight.

## 6. Never
1. Bouncy cartoon motion on anything but the amber knob.
2. Amber used for decoration (it means "your decision").
3. Confetti, sparkle bursts, lens flares.
4. Text or numbers that are not real.
5. Motion that ignores prefers-reduced-motion (show the held frame instead).

## 7. Done right: the launch
Night. Motes of cyan light drift in from the edges and gather into a thin line, the plate. The silver dome settles onto it from above, then lifts a hair: light spills out of the gap, and the gap is the A's crossbar. The amber knob springs on, a glint runs across the metal, "Alfred" rises letter by letter. Motes keep drifting up through the light while the app loads.
