#!/usr/bin/env python3
"""De-Rustify syntax: mut params, ! Error, unified else, Bot(...)
constructors, contextual enum inference, arrow trailing lambdas,
and the canonical katcord bot shape against stub modules."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KATC = [sys.executable, os.path.join(ROOT, "katc.py")]


def run_src(src, files=None):
    td = tempfile.mkdtemp()
    for name, text in (files or {}).items():
        path = os.path.join(td, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
    main = os.path.join(td, "main.kat")
    with open(main, "w") as f:
        f.write(src)
    return subprocess.run(KATC + ["run", main], capture_output=True,
                          text=True, timeout=60)


class SyntaxEvolution(unittest.TestCase):
    def test_else_forms_and_bang_main(self):
        r = run_src("""#strict
fn find(xs: &Vec<i64>, want: i64) -> Option<i64> {
    for x in xs { if x == want { return Some(x) } }
    return None
}
fn main() ! Error {
    val xs: Vec<i64> = [1, 2, 3]
    val a = find(&xs, 2) else fail "missing"
    val b = find(&xs, 9) else 42
    val c: Option<i64> = None
    val d = c else { println("diverge"); return }
    println("{a} {b} {d}")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "diverge")

    def test_else_fail_exits_one_with_message(self):
        r = run_src("""#strict
fn main() ! Error {
    val v = envGet("KAT_DEFINITELY_MISSING_XYZ")
        else fail "TOKEN not set"
    println(v)
}
""")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error: TOKEN not set", r.stderr)

    def test_mut_param_constructor_enum_inference(self):
        r = run_src("""#strict
enum Intent { Guilds, GuildMessages }
struct Bot { token: str, intents: Vec<Intent> }
fn configure(bot: mut Bot) { bot.intents.push(GuildMessages) }
fn main() {
    var bot = Bot("secret", [Guilds])
    configure(&mut bot)
    println("{bot.token} {len(bot.intents)}")
}
""")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("secret 2", r.stdout)

    def test_else_on_non_option_rejected(self):
        r = run_src("""#strict
fn main() { val x = 1 else 2
    println(x) }
""")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("error[E_TRY]", r.stderr)

    def test_canonical_bot_shape_with_stubs(self):
        katcord = """#strict
pub enum Intents { Guilds, GuildMessages, MessageContent }
pub struct Embed { titleText: str, desc: str, col: i64,
                     foot: str }
pub fn embed() -> Embed {
    return Embed { titleText: "", desc: "", col: 0, foot: "" }
}
impl Embed {
    fn title(move self, t: str) -> Embed {
        var e = self
        e.titleText = t
        return e
    }
    fn description(move self, d: str) -> Embed {
        var e = self
        e.desc = d
        return e
    }
    fn color(move self, c: i64) -> Embed {
        var e = self
        e.col = c
        return e
    }
    fn footer(move self, f: str) -> Embed {
        var e = self
        e.foot = f
        return e
    }
}
pub struct User { name: str }
pub struct Guild { id: i64 }
impl Guild {
    fn kick(self, target: &User, reason: &str)
            -> Result<i64, str> {
        return Ok(0)
    }
}
pub struct Ctx { guild: Guild }
impl Ctx {
    fn latencyMs(self) -> i64 { return 12 }
    fn reply(self, text: str) -> Result<i64, str> {
        println(text)
        return Ok(0)
    }
    fn replyEmbed(self, e: Embed) -> Result<i64, str> {
        println(e.titleText)
        println(e.desc)
        return Ok(0)
    }
    fn argUser(self, i: i64) -> Option<User> {
        return Some(User { name: "target" })
    }
    fn argText(self, i: i64) -> Option<str> { return None }
}
pub struct Bot { token: str, prefixText: str,
                 intentsList: Vec<Intents>,
                 handlers: Vec<fn(&Ctx) -> Result<i64, str>> }
impl Bot {
    fn prefix(move self, p: str) -> Bot {
        var b = self
        b.prefixText = p
        return b
    }
    fn intents(move self, xs: Vec<Intents>) -> Bot {
        var b = self
        b.intentsList = xs
        return b
    }
    fn use(move self, module: fn(mut Bot) -> void) -> Bot {
        var copy = self
        module(&mut copy)
        return copy
    }
    fn command(bot: mut Bot, name: str,
               handler: fn(&Ctx) -> Result<i64, str>) {
        bot.handlers.push(handler)
    }
    fn onReady(self, cb: fn(User) -> void) {
        cb(User { name: "katbot" })
    }
    fn run(self) -> Result<i64, str> {
        val ctx = Ctx { guild: Guild { id: 1 } }
        for h in self.handlers { h(&ctx)? }
        return Ok(0)
    }
}
"""
        main = """#strict
import "katcord.kat"
fn pingModule(bot: mut Bot) {
    bot.command("ping") { ctx ->
        val ms = ctx.latencyMs()
        ctx.replyEmbed(embed().title("Pong!")
            .description("Latency: {ms}ms")
            .color(0xffd60a).footer("Kat"))?
    }
}
fn modModule(bot: mut Bot) {
    bot.command("kick") { ctx ->
        val target = ctx.argUser(0) else {
            ctx.reply("Usage: !kick @user [reason]")?
            return Ok(0)
        }
        val reason = ctx.argText(1) else "no reason"
        ctx.guild.kick(target, reason)
            .withContext("kicking {target.name}")?
        ctx.reply("Kicked {target.name}: {reason}")?
    }
}
fn main() ! Error {
    val token = envGet("DISCORD_TOKEN")
        else fail "DISCORD_TOKEN not set"
    val noIntents: Vec<Intents> = Vec.new()
    val noHandlers: Vec<fn(&Ctx) -> Result<i64, str>> = Vec.new()
    var bot = Bot(token, "!", noIntents, noHandlers)
        .prefix("!")
        .intents([Guilds, GuildMessages, MessageContent])
        .use(pingModule)
        .use(modModule)
    bot.onReady { user -> println("online as {user.name}") }
    bot.run()?
}
"""
        env = dict(os.environ, DISCORD_TOKEN="stub-token")
        td = tempfile.mkdtemp()
        with open(os.path.join(td, "katcord.kat"), "w") as f:
            f.write(katcord)
        with open(os.path.join(td, "main.kat"), "w") as f:
            f.write(main)
        r = subprocess.run(KATC + ["run", os.path.join(td, "main.kat")],
                           capture_output=True, text=True,
                           timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        for needle in ("online as katbot", "Pong!",
                       "Latency: 12ms", "Kicked target: no reason"):
            self.assertIn(needle, r.stdout)


if __name__ == "__main__":
    unittest.main()
