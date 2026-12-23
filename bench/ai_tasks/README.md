# AI-native benchmark: 30 tasks, first-pass compile rate

Phase 4 credibility harness (see `AGENTS.md`). Thirty small,
self-contained programming tasks spanning basics, control flow,
collections, structs/enums, generics, closures, ownership, `defer`,
`Option`/`Result` + `?`, arrays, strings, channels, and `Mutex`.
Each task in `tasks.json` has a prompt written the way it would be
handed to an AI tool, a reference solution in `solutions/`, and the
exact expected stdout.

## Honest scope note

**The shipped solutions were authored by an agent with the docs
(`docs/llms-full.txt`, `docs/AI-GUIDE.md`, `examples/`) in hand and
iterated until they compiled. They are reference solutions, not the
output of an external AI run.** So the harness reporting 30/30 on
them proves the tasks are solvable and the expected outputs are
real; it does *not* prove any model writes Kat first-try. The
first-pass compile rate only becomes a measurement when the
solutions are replaced by one-shot model output (protocol below).
Do not quote the reference-solution rate as an AI result.

Even authoring with docs in hand, two of the thirty first drafts
failed to compile, both on ownership rules an AI is likely to trip
on: moving an iterated `Vec<str>` element into `Map.set`
(`E_MOVE`: partial move out of the iterated array — copy with
`w + ""` first, and bind the count before `set` moves the key), and
`inv.set("apples", inv.get("apples") + 5)` leaving `inv` borrowed
so a later `remove` is rejected (`E_BORROW` — bind the value to a
`val` first). Those are exactly the failure classes this benchmark
exists to count.

## Running the harness

```sh
python3 bench/ai_tasks/run_ai_tasks.py          # katc check --json each
python3 bench/ai_tasks/run_ai_tasks.py --run    # + run, diff stdout
python3 bench/ai_tasks/run_ai_tasks.py --json-out results.json
```

Per task it runs `katc check <solution> --json` once and reports
whether it compiled and whether it was warning-free, then the
first-pass compile rate and warning-free rate over all 30. With
`--run` it also executes each compiled solution and compares stdout
to `expected_stdout`, catching compile-but-wrong solutions. Exit
code is 1 if anything fails.

## Measuring a real AI (protocol)

1. Give the model `docs/llms-full.txt` plus one task's `prompt`
   from `tasks.json`. Nothing else: no examples beyond what
   llms-full contains, no compiler feedback.
2. Save its single response, unedited, as that task's solution
   file (in a copy of this directory, so reference solutions stay
   intact for comparison).
3. Run the harness. The compile rate over the 30 is the
   first-pass rate; `--run` adds the correctness rate.
4. Optional second metric, reported separately and never merged
   into first-pass: feed the `--json` diagnostics back for up to
   N fix iterations (or run `katc check --fix` where supported)
   and record iterations-to-compile per task.

Keep the model name/version, date, and the exact llms-full
revision with any published number; a rate without those is not
defensible.
