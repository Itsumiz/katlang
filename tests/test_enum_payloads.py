#!/usr/bin/env python3
"""Payload enum variants: enum Shape { Circle(f64), None }, built
Shape.Circle(1.5), bound in match Shape.Circle(r) => ... One payload
per variant (struct for several). All-copy payloads keep the enum a
copy type; str/struct/array payloads make it move like the payload.
Equality is tag+payload deep, ordering tag then payload, printing
Name(payload). Unit-only enums keep the bare-tag representation.
python3 -m unittest tests.test_enum_payloads -v
"""
import json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = os.path.join(ROOT, "katc.py")


def run_kat(args, src):
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "prog.kat")
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
        return subprocess.run([sys.executable, KATC] + args + [path],
                              capture_output=True, text=True, timeout=60)


SHAPE = ('enum Shape {\n'
         '    Circle(f64),\n'
         '    Rect(f64),\n'
         '    None\n'
         '}\n')


class EnumPayloads(unittest.TestCase):
    def assert_run(self, src, expected):
        r = run_kat(["run"], src)
        self.assertEqual(r.returncode, 0, f"{src}\n{r.stdout}\n{r.stderr}")
        self.assertEqual(r.stdout.strip().splitlines(), expected)

    def assert_error(self, src, code, needle):
        r = run_kat(["check", "--json"], src)
        self.assertNotEqual(r.returncode, 0, src)
        diag = json.loads(r.stdout)["diagnostics"][0]
        self.assertEqual(diag["code"], code, diag)
        self.assertIn(needle, diag["message"] + (diag["hint"] or ""))

    def test_construct_match_bind_print(self):
        self.assert_run(
            '#strict\n' + SHAPE +
            'fn area(s: &Shape) -> f64 {\n'
            '    return match s {\n'
            '        Shape.Circle(r) => 3.0 * r * r,\n'
            '        Shape.Rect(w) => w * w,\n'
            '        Shape.None => 0.0,\n'
            '    };\n'
            '}\n'
            'fn main() {\n'
            '    val a: Shape = Shape.Circle(2);  // i64 widens to f64\n'
            '    val b = a;  // copy payloads: enum copies\n'
            '    println(area(&a)); println(b); println("{a}");\n'
            '    println(strOf(Shape.Rect(1.5)));\n'
            '    println(Shape.None);\n'
            '    match a {\n'
            '        Shape.Circle(r) => println("r={r}");\n'
            '        Shape.Rect(w) => println("w={w}");\n'
            '        Shape.None => println("none");\n'
            '    }\n'
            '    match Shape.None {\n'
            '        Shape.Circle => println("c");\n'  # no binding: ignore
            '        Shape.Rect(_) => println("r");\n'
            '        Shape.None => println("ignored ok");\n'
            '    }\n'
            '}\n',
            ["12.0", "Circle(2.0)", "Circle(2.0)", "Rect(1.5)",
             "None", "r=2.0", "ignored ok"])

    def test_equality_and_ordering(self):
        self.assert_run(
            '#strict\n' + SHAPE +
            'enum Msg { Text(str), Code(i64), Empty }\n'
            'fn main() {\n'
            '    println(Shape.Circle(1.0) == Shape.Circle(1.0));\n'
            '    println(Shape.Circle(1.0) != Shape.Circle(2.0));\n'
            '    println(Shape.Circle(9.0) == Shape.Rect(9.0));\n'
            '    println(Shape.Circle(1.0) < Shape.Circle(2.0));\n'
            '    println(Shape.None > Shape.Rect(0.0));\n'
            '    println(Msg.Text("a") < Msg.Text("b"));\n'
            '    println(Msg.Text("x" + "y") == Msg.Text("xy"));\n'
            '    println(Msg.Code(3) >= Msg.Code(3));\n'
            '}\n',
            ["true", "true", "false", "true", "true", "true",
             "true", "true"])

    def test_str_payload_moves(self):
        src = ('#strict\n'
               'enum Msg { Text(str), Empty }\n'
               'fn eat(m: Msg) { println(m); }\n'
               'fn main() {\n'
               '    var m: Msg = Msg.Text("hi");\n'
               '    val n = m;\n'
               '    eat(n);\n'
               '    println(m);\n'  # moved: error
               '}\n')
        self.assert_error(src, "E_MOVE", "moved")
        # Reassigning reinitializes; binding reads in place.
        self.assert_run(
            '#strict\n'
            'enum Msg { Text(str), Empty }\n'
            'fn main() {\n'
            '    var m: Msg = Msg.Text("hi" + "!");\n'
            '    match m {\n'
            '        Msg.Text(t) => println(t + "?");\n'
            '        Msg.Empty => println("e");\n'
            '    }\n'
            '    m = Msg.Empty;\n'
            '    println(m);\n'
            '}\n',
            ["hi!?", "Empty"])

    def test_binding_is_a_view(self):
        # Moving an owned payload out of the binding: partial move.
        self.assert_error(
            '#strict\n'
            'enum Msg { Text(str), Empty }\n'
            'fn eat(s: str) { println(s); }\n'
            'fn main() {\n'
            '    var m: Msg = Msg.Text("hi");\n'
            '    match m {\n'
            '        Msg.Text(t) => { eat(t); }\n'
            '        Msg.Empty => println("e");\n'
            '    }\n'
            '}\n', "E_MOVE", "partial move")
        # Mutating the scrutinee under an owned binding: borrowed.
        self.assert_error(
            '#strict\n'
            'enum Msg { Text(str), Empty }\n'
            'fn main() {\n'
            '    var m: Msg = Msg.Text("hi");\n'
            '    match m {\n'
            '        Msg.Text(t) => { m = Msg.Empty; println(t); }\n'
            '        Msg.Empty => println("e");\n'
            '    }\n'
            '}\n', "E_BORROW", "borrowed")

    def test_struct_array_nested_payloads(self):
        self.assert_run(
            '#strict\n'
            'enum Color { Red, Green }\n'
            'struct Point { x: i64, y: i64 }\n'
            'enum Event {\n'
            '    Paint(Color),\n'
            '    Move(Point),\n'
            '    Path([i64; 3]),\n'
            '    Quit\n'
            '}\n'
            'struct Holder { ev: Event, n: i64 }\n'
            'fn main() {\n'
            '    val e: Event = Event.Move(Point { x: 3, y: 4 });\n'
            '    println(e);\n'
            '    println(e == Event.Move(Point { x: 3, y: 4 }));\n'
            '    println(e == Event.Move(Point { x: 3, y: 5 }));\n'
            '    match e {\n'
            '        Event.Paint(c) => println(c);\n'
            '        Event.Move(p) => println(p.x + p.y);\n'
            '        Event.Path(xs) => println(xs[2]);\n'
            '        Event.Quit => println("quit");\n'
            '    }\n'
            '    val h: Holder = Holder { ev: Event.Paint(Color.Red), n: 1 };\n'
            '    println(h.ev);\n'
            '    val xs: [Event; 2] = [Event.Paint(Color.Green), Event.Quit];\n'
            '    for ev in xs { println(ev); }\n'
            '    var a: Event = Event.Path([1, 2, 3]);\n'
            '    var b: Event = Event.Quit;\n'
            '    swap(a, b);\n'
            '    println(a); println(b);\n'
            '}\n',
            ["Move(Point { x: 3, y: 4 })", "true", "false", "7",
             "Paint(Red)", "Paint(Green)", "Quit", "Quit",
             "Path([1, 2, 3])"])

    def test_nonstrict_gc_reclaims_payloads(self):
        r = run_kat(["run"],
                    '#nonstrict\n'
                    'enum Msg { Text(str), Empty }\n'
                    'fn main() {\n'
                    '    var m: Msg = Msg.Empty;\n'
                    '    for i in 0..50000 {\n'
                    '        m = Msg.Text("item-" + strOf(i));\n'
                    '    }\n'
                    '    println(m);\n'
                    '    gcCollect();\n'
                    '    println(gcLive() < 100);\n'
                    '}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines(),
                         ['Text("item-49999")', "true"])

    def test_unused_binding_warning(self):
        r = run_kat(["check"],
                    '#strict\n' + SHAPE +
                    'fn main() {\n'
                    '    val s: Shape = Shape.Circle(1.0);\n'
                    '    match s {\n'
                    '        Shape.Circle(r) => println("x");\n'
                    '        Shape.Rect(_w) => println("y");\n'
                    '        Shape.None => println("n");\n'
                    '    }\n'
                    '}\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("unused match binding 'r'", r.stderr)
        self.assertNotIn("'_w'", r.stderr)

    def test_errors(self):
        base = '#strict\n' + SHAPE
        # Bare payload variant
        self.assert_error(
            base + 'fn main() { val s: Shape = Shape.Circle; '
                   'println(s); }\n',
            "E_ENUM", "carries a f64 payload")
        # Payload given to a unit variant
        self.assert_error(
            base + 'fn main() { val s: Shape = Shape.None(1.0); '
                   'println(s); }\n',
            "E_ENUM", "unit variant")
        # Wrong payload type / arity
        self.assert_error(
            base + 'fn main() { val s: Shape = Shape.Circle("x"); '
                   'println(s); }\n',
            "E_TYPE", "payload is f64")
        self.assert_error(
            base + 'fn main() { val s: Shape = Shape.Circle(1.0, 2.0); '
                   'println(s); }\n',
            "E_ARITY", "1 payload")
        # Unknown variant suggests the closest
        self.assert_error(
            base + 'fn main() { val s: Shape = Shape.Circl(1.0); '
                   'println(s); }\n',
            "E_NAME", "did you mean 'Circle'?")
        # Binding a unit variant
        self.assert_error(
            base + 'fn main() { val s: Shape = Shape.None; '
                   'match s { Shape.Circle(r) => println(r); '
                   'Shape.Rect(w) => println(w); '
                   'Shape.None(x) => println(x); } }\n',
            "E_MATCH", "no payload to bind")
        # Or-pattern binding
        self.assert_error(
            base + 'fn main() { val s: Shape = Shape.None; '
                   'match s { Shape.Circle(r) | Shape.Rect(r) => '
                   'println(r); Shape.None => println(0); } }\n',
            "E_MATCH", "or-pattern")
        # Two payload types in the declaration
        self.assert_error(
            '#strict\n'
            'enum Pair { Both(i64, i64) }\n'
            'fn main() { println(1); }\n',
            "E_ENUM", "one value")
        # Reference payload
        self.assert_error(
            '#strict\n'
            'enum Ref { Of(&i64), None }\n'
            'fn main() { println(1); }\n',
            "E_ENUM", "cannot be a reference")
        # Recursive by value, direct and through a struct
        self.assert_error(
            '#strict\n'
            'enum Node { Leaf(i64), Wrap(Node) }\n'
            'fn main() { println(1); }\n',
            "E_ENUM", "recursive by value")
        self.assert_error(
            '#strict\n'
            'struct Box { inner: Node }\n'
            'enum Node { Leaf(i64), Wrap(Box) }\n'
            'fn main() { println(1); }\n',
            "E_STRUCT", "recursive by value")
        # Ordering a struct payload
        self.assert_error(
            '#strict\n'
            'struct Point { x: i64, y: i64 }\n'
            'enum Event { Move(Point), Quit }\n'
            'fn main() { println(Event.Quit < Event.Quit); }\n',
            "E_TYPE", "cannot order")


if __name__ == "__main__":
    unittest.main()
