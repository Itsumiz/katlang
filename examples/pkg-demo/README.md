# pkg-demo 🐾

End-to-end katpkg demo:

```sh
cd examples/pkg-demo
katpkg install     # fetches json + mathx into kat_modules/, writes kat.lock
katc run main.kat
# {"name":"Kaity","score":100}
# name = Kaity, clamped score = 100
# gcd(48, 36) = 12
```
