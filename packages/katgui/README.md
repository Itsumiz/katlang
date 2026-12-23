# katgui 🐱

Native GUI for Kat. Retained widgets over X11 (dlopen, Linux
first; Win32/macOS roadmap). No webview, no HTML. Dark theme,
yellow accent `#ffd60a`. Demo binary: ~19 KiB.

```kat
#strict
import "vendor/katgui"
fn main() {
    var win = Window.new("Kat App", 480, 360)
    win.label("hello Kaity 🐱")
    val count = win.label("count: 0")
    val n = atomicI64(0)
    win.button("click me", |_x| { n.add(1) })
    win.onTick(|w| { w.setText(count, "count: {n.get()}") })
    win.run()
}
```

Widgets: `label button checkbox slider`, `setText/text/value`,
`onTick` (per-frame refresh), `click(x,y)` event routing
(unit-tested headless), `draw/run`. Roadmap: text input, list,
image/canvas, layout rows/columns, keyboard events, timers,
Wayland/Win32/macOS backends, real font rendering (X11 core
font today — emoji glyphs do not render yet).
Screenshot: `examples/katgui-demo/screenshot.png` (Xvfb).
