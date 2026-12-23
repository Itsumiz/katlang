# katcord 🐱

Discord bot library for Kat. REST over real TLS (`httpsRequest`,
OpenSSL via dlopen, certificate + hostname verified), pretty
embeds by default (yellow `#ffd60a`, footer `Kat 🐱`), camelCase,
#strict-friendly. Binary is tens of KiB; idle RSS single-digit MiB.

```kat
#strict
import "vendor/katcord"
fn main() {
    var bot = Bot.new(envGet("DISCORD_TOKEN") else "")
    bot.command("ping", |ctx| { ctx.reply("pong 🏓 {ctx.pingMs}ms") })
    bot.onMessage(|msg| {
        if msg.content == "hi kat" { msg.reply("hi {msg.author} 🐱") }
    })
    bot.watch(envGet("DISCORD_CHANNEL") else "")
    bot.run()
}
```

Embeds: `Embed.new().title("..").description("..").field("k","v",true).color(0xffd60a).footer("Kat 🐱")`,
send with `ctx.replyEmbed(embed)`. 429s retry once after a pause.

## Honest staging

- **Real today:** REST send message/embed, command router
  (`bot.dispatch` unit-tested), embed builder, 429 retry,
  `bot.run()` REST-polls watched channels (2s) and dispatches.
- **Next stage:** gateway websocket (needs a persistent TLS
  socket + WS framing builtin; `httpsRequest` is one-shot),
  slash-command registration/interactions, edit/delete helpers,
  full author/member parsing (polling extraction is minimal).
  Nothing here fakes a connection: without a token it cannot run.

## Setup (Kaity)

1. discord.com/developers → New Application → Bot → copy token.
2. Enable **Message Content Intent** (needed for prefix commands).
3. Invite: `https://discord.com/oauth2/authorize?client_id=YOUR_ID&scope=bot&permissions=3072`
4. `DISCORD_TOKEN=... DISCORD_CHANNEL=... ./your-bot`
   Token from env only — never code, chat, or logs.
