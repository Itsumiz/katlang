#!/usr/bin/env python3
"""Steal list landed: pipe |>, trailing lambdas, vendor imports,
REPL, katcord embed/dispatch, katgui widget logic.
python3 -m unittest tests.test_steal_list -v
"""
import os, subprocess, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]
def run_src(src, cmd="run", cwd=None, inp=None):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f: f.write(src)
        return subprocess.run(KATC + [cmd, path], capture_output=True,
                              timeout=60, cwd=cwd, input=inp)
class T(unittest.TestCase):
    def ok(self, src, expected):
        r = run_src(src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout!r}\n{r.stderr!r}")
        self.assertEqual(r.stdout.decode().strip(), expected)
    def test_pipe(self):
        self.ok("#strict\nfn double(x: i64) -> i64 { return x * 2 }\n"
                "fn add(x: i64, y: i64) -> i64 { return x + y }\n"
                "fn main() { println(20 |> add(1) |> double) }", "42")
    def test_pipe_builtin(self):
        self.ok('#strict\nfn main() { println("kaity" |> len) }', "5")
    def test_trailing_lambda(self):
        self.ok("#strict\nfn main() { var xs: Vec<i64> = Vec.new()\n"
                "xs.push(21)\nval d = xs.map { |x| x * 2 }\n"
                "println(d.get(0)) }", "42")
    def test_vendor_import(self):
        r = run_src('#strict\nimport "vendor/mathx"\n'
                    'fn main() { println(mxGcd(48, 36)) }')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode().strip(), "12")
    def test_repl(self):
        r = subprocess.run(KATC + ["repl"], capture_output=True,
                           timeout=60, input=b"val x = 41\nx + 1\n:q\n")
        self.assertIn(b"42", r.stdout)
    def test_katcord_embed_dispatch(self):
        src = ('#strict\nimport "packages/katcord/katcord.kat"\n'
               'fn main() {\n'
               ' val e = Embed.new().title("hi").field("a", "b", true)\n'
               ' println(contains(e.toJson(), "\\"color\\":16766986"))\n'
               ' var bot = Bot.new("t")\n'
               ' bot.command("ping", |ctx| println("pong {ctx.args}"))\n'
               ' val ctx = Ctx { token: "t", channelId: "1", author: "k",'
               ' content: "!ping yo", args: "", pingMs: 1 }\n'
               ' println(bot.dispatch(ctx)) }')
        with tempfile.NamedTemporaryFile("w", suffix=".kat", dir=ROOT,
                                         delete=False) as f:
            f.write(src); path = f.name
        try:
            r = subprocess.run(KATC + ["run", path], capture_output=True,
                               timeout=60)
        finally:
            os.unlink(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode().strip(), "true\npong yo\ntrue")
    def test_katgui_click_logic(self):
        src = ('#strict\nimport "packages/katgui/gui.kat"\n'
               'fn main() {\n'
               ' var win = Window.new("t", 400, 300)\n'
               ' val n = atomicI64(0)\n'
               ' win.label("hi")\n'
               ' win.button("go", |_x| { n.add(1) })\n'
               ' val c = win.checkbox("dark", true)\n'
               ' println(win.click(20, 60))\n'
               ' println(n.get())\n'
               ' println(win.click(20, 110))\n'
               ' println(win.value(c)) }')
        with tempfile.NamedTemporaryFile("w", suffix=".kat", dir=ROOT,
                                         delete=False) as f:
            f.write(src); path = f.name
        try:
            r = subprocess.run(KATC + ["run", path], capture_output=True,
                               timeout=60)
        finally:
            os.unlink(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.decode().strip(),
                         "true\n1\ntrue\n0")
if __name__ == "__main__": unittest.main()
