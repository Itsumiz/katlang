# Kat proof program

A 1,000+ LOC multi-file Kat program (~1,450 LOC, 7 modules):
a deterministic tier-list engine.

- `model.kat` — tiers, players, match records, rating math, `Show` trait
- `parse.kat` — text roster format, typed `ParseError`s, round-trip
- `store.kat` — registry (Vec + Map index), promotion/demotion bands
- `stats.kat` — generics, distributions, head-to-head
- `query.kat` — leaderboards, search, pagination
- `report.kat` — fixed-width tables
- `main.kat` — seeded 243-player season, parallel aggregation,
  mutex counter, file round-trip, self-asserted invariants

```sh
katc run examples/proof/main.kat
katc build examples/proof/main.kat --target llvm -o proof && ./proof
```

Output is deterministic and byte-identical on the C99 and LLVM
backends; `tests/test_proof_program.py` proves it and keeps the
program warning-clean.
