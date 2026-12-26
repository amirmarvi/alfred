# Alfred's logo and launch splash

- `mk.py DIR` draws the logo ("the reveal") into DIR: icon.svg, icon-square.svg (maskable), apple.svg, mark.svg.
- `splash.js` is the launch splash: one clock, `window.seek(seconds)` draws any frame.
- `build.py DIR ui/` inlines the splash into ui/index.html (between the `splash` markers) and writes DIR/effect.html.
- `effect.html?render` is the standalone splash for exporting video: call `seek(t)` per frame.
- PNG icons are rendered from the SVGs in a browser (canvas), Android vectors live in android/.../res/drawable.
Look and motion rules: brand.md and MOTION.md in the repo root.
