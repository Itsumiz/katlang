# The 1,000+ LOC multi-file proof program (examples/proof/):
# a deterministic tier-list engine across 7 modules -- model,
# parse, store, stats, query, report, main -- exercising pub
# visibility, traits, generics, payload enums, Result/Option,
# Vec/Map, closures, spawn/chan/mutex, file IO and text
# round-trips. It must run byte-identical on the C99 and LLVM
# backends, warning-clean. Building it found four real bugs;
# each has a regression test below:
#  1. C99: enum impl method calling another method on self
#     emitted a value where the callee expects a pointer (ICE).
#  2. LLVM: method call on an enum variant receiver
#     (Tier.HT1.label()) was a pointed "not yet" error.
#  3. C99: spawn move-capturing an owned local left the
#     local's drop flag set, freeing the buffer under the
#     thread (garbage sums).
#  4. LLVM: inferred &str view bindings (val raw = xs.get(i))
#     registered an owned-str drop, freeing the lender's
#     string; a later reallocation turned the lender's own
#     drop into a free of the new owner.
#  5. Both: padStart/padEnd returned the input pointer when
#     no padding was needed, so dropping a fresh-temp input
#     left the result dangling.
#  6. C99: a temporary user/trait method receiver
#     (makePlayer().show()) took &temp inside a nested
#     statement expression; the callee read it after its
#     scope (ASan stack-use-after-scope). The proof program
#     is ASan+UBSan clean after the fix.
import os, pathlib, shutil, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
KATC = [sys.executable, str(ROOT / "katc.py")]
CLANG = shutil.which("clang")
PROOF = ROOT / "examples" / "proof"


class ProofCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="kat-proof-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_katc(self, args, cwd=None):
        env = dict(os.environ)
        env.pop("KAT_LINK", None)
        return subprocess.run(KATC + args, cwd=cwd or self.dir,
                              env=env, capture_output=True,
                              text=True, timeout=180)

    def build_run_both(self, src):
        """Run src on C99 and LLVM; assert identical stdout."""
        path = os.path.join(self.dir, "prog.kat")
        with open(path, "w") as f:
            f.write(src)
        outs = []
        for target in (None, "llvm"):
            if target == "llvm" and not CLANG:
                self.skipTest("no clang for LLVM backend")
            exe = os.path.join(self.dir,
                               "prog-" + (target or "c99"))
            args = ["build", path, "-o", exe]
            if target:
                args += ["--target", target]
            r = self.run_katc(args)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            out = subprocess.run([exe], cwd=self.dir,
                                 capture_output=True, text=True,
                                 timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            outs.append(out.stdout)
        self.assertEqual(outs[0], outs[1])
        return outs[0]


class TestProofProgram(ProofCase):
    def test_over_1000_loc_multi_file(self):
        files = sorted(PROOF.glob("*.kat"))
        self.assertGreaterEqual(len(files), 5)
        total = sum(len(f.read_text().splitlines())
                    for f in files)
        self.assertGreater(total, 1000,
                           f"proof is {total} LOC")

    def test_warning_clean(self):
        r = self.run_katc(["check", str(PROOF / "main.kat"),
                           "--deny-warnings"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_identical_output_both_backends(self):
        if not CLANG:
            self.skipTest("no clang for LLVM backend")
        outs = []
        for target in (None, "llvm"):
            exe = os.path.join(self.dir,
                               "proof-" + (target or "c99"))
            args = ["build", str(PROOF / "main.kat"), "-o", exe]
            if target:
                args += ["--target", target]
            r = self.run_katc(args)
            self.assertEqual(r.returncode, 0,
                             r.stdout + r.stderr)
            out = subprocess.run([exe], cwd=self.dir,
                                 capture_output=True, text=True,
                                 timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            outs.append(out.stdout)
            # The file round-trip cleans up after itself.
            self.assertFalse(os.path.exists(
                os.path.join(self.dir, "kat-proof-roster.txt")))
        self.assertEqual(outs[0], outs[1])
        for needle in ("parsed=243 errors=4",
                       "registered=243",
                       "invariant failures=0",
                       "mutex counter=2000",
                       "roundtrip players=243 errors=0",
                       "file cleaned=true",
                       "proof ok"):
            self.assertIn(needle, outs[0])


ENUM_SELF = """#strict
enum Tier { HT1, LT1 }
impl Tier {
    fn rank(self) -> i64 {
        match self {
            Tier.HT1 => return 0,
            Tier.LT1 => return 1,
        }
    }
    fn isHigh(self) -> bool {
        return self.rank() == 0
    }
}
fn main() {
    println(Tier.HT1.isHigh())
    println(Tier.LT1.rank())
    val t = Tier.LT1
    println(t.isHigh())
}
"""

SPAWN_CAPTURE = """#strict
fn main() {
    val results = chan<i64>(4)
    var worker = 0
    while worker < 4 {
        var ratings: Vec<i64> = Vec.new()
        var i = 0
        while i < 100 {
            ratings.push(worker * 1000 + i)
            i += 1
        }
        spawn {
            var partial = 0
            for rating in ratings {
                partial += rating
            }
            results.send(partial)
        }
        worker += 1
    }
    var sum = 0
    var received = 0
    while received < 4 {
        sum += results.recv()
        received += 1
    }
    println(sum)
}
"""

STR_VIEW = """#strict
struct Player { name: str, rating: i64 }
fn make(line: &str) -> Result<Player, str> {
    val fields = split(line, "|")
    val name = fields.get(0)
    return Ok(Player { name: name + "", rating: 0 })
}
fn build(text: &str) -> Vec<Player> {
    var players: Vec<Player> = Vec.new()
    val lines = split(text, "\\n")
    var i = 0
    while i < lines.len() {
        val raw = lines.get(i)
        val line = trim(raw)
        if len(line) > 0 {
            val parsed = make(&line)
            if parsed.isOk() {
                players.push(parsed.unwrapOr(
                    Player { name: "?", rating: 0 }))
            }
        }
        i += 1
    }
    return players
}
fn main() {
    var text = ""
    var i = 0
    while i < 243 {
        text = text + "player{i}|LT5\\n"
        i += 1
    }
    val players = build(&text)
    println(players.len())
    println(allocLive())
    var junk: Vec<str> = Vec.new()
    var j = 0
    while j < 50 {
        junk.push("junkjunk{j}")
        j += 1
    }
    println(players.get(10).name)
    println(players.get(242).name)
    println(junk.len())
}
"""

PAD_ALIAS = """#strict
fn milliText(milli: i64) -> str {
    val whole = milli / 1000
    val frac = milli % 1000
    val fracText = padStart(strOf(frac), 3, "0")
    return "{whole}.{fracText}"
}
fn main() {
    println(milliText(17452))
    println(milliText(7007))
    val padded = padEnd(strOf(12345), 3, "x")
    println(padded)
}
"""


TEMP_RECEIVER = """#strict
enum Tier { HT1, LT1 }
impl Tier {
    fn label(self) -> str {
        match self {
            Tier.HT1 => return "HT1",
            Tier.LT1 => return "LT1",
        }
    }
}
struct Player { name: str, tier: Tier }
trait Show { fn show(self) -> str }
impl Show for Player {
    fn show(self) -> str {
        val label = self.tier.label()
        return "{self.name} {label}"
    }
}
fn make() -> Player {
    return Player { name: "kaity", tier: Tier.LT1 }
}
fn main() {
    println(make().show())
    println(allocLive())
}
"""


class TestProofRegressions(ProofCase):
    def test_enum_method_on_self_and_variant(self):
        self.assertEqual(self.build_run_both(ENUM_SELF),
                         "true\n1\nfalse\n")

    def test_spawn_move_capture_owned_local(self):
        self.assertEqual(self.build_run_both(SPAWN_CAPTURE),
                         "619800\n")

    def test_str_view_binding_does_not_drop_lender(self):
        out = self.build_run_both(STR_VIEW)
        lines = out.splitlines()
        self.assertEqual(lines[0], "243")
        # 243 names + Vec buffer + text stay live; the buggy
        # LLVM build reported ~12 (names freed at return).
        self.assertGreater(int(lines[1]), 240)
        self.assertEqual(lines[2:], ["player10", "player242",
                                      "50"])

    def test_temporary_method_receiver(self):
        self.assertEqual(self.build_run_both(TEMP_RECEIVER),
                         "kaity LT1\n0\n")

    def test_pad_no_padding_returns_copy(self):
        self.assertEqual(self.build_run_both(PAD_ALIAS),
                         "17.452\n7.007\n12345\n")


if __name__ == "__main__":
    unittest.main()
