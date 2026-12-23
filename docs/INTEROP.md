# #strict / #nonstrict interop — gradual strictness

Kat's first line is the memory model:

- `#strict` — ownership + borrow checking, deterministic RAII drops,
  no garbage collector, no hidden runtime. An all-`#strict` binary
  contains zero GC symbols.
- `#nonstrict` — GC-managed aliasing, no borrow rules. Type errors
  are still errors.

## The one-way rule

Interop is **one-way**:

- A `#nonstrict` file **may import `#strict` files**. Start a program
  in `#nonstrict`, then tighten it file by file: each file you flip
  to `#strict` gets borrow checking and deterministic drops, and the
  rest of the program keeps working. That is gradual strictness.
- A `#strict` file **may not import `#nonstrict` files**. That would
  pull a hidden GC runtime into a zero-runtime program, so it is a
  pointed compile error (`E_IMPORT`) at the import statement.
- A file with no directive inherits its importer's mode.

Each function is checked under its own file's directive, so a
`#strict` library keeps its guarantees even when called from
`#nonstrict` code.

## Boundary rules

Values cross the boundary by the usual Kat rules — there is no
marshalling layer and no copy you didn't write:

- **Scalars** (`i64`, `f64`, `bool`) copy.
- **Borrows** (`&T`) lend: a `#nonstrict` caller can pass `&x` (or
  rely on auto-borrow) into a `#strict` function; the strict side
  reads through the pointer and cannot keep it past the call
  (borrow-escape rules apply inside the strict file).
- **Owned values** (`str`, `Vec<T>`, structs, enums) move. In a
  mixed program the GC runtime is linked and owns allocations at the
  boundary: strict code is still borrow-checked, but its RAII drop
  glue is disabled in favour of the collector, so a value handed to
  `#nonstrict` code is never freed under it. In an all-`#strict`
  program there is no collector and drops are deterministic.
- **`&mut T` moves** in both modes' strict files: aliasing a mutable
  borrow is rejected wherever `#strict` rules apply.

## Threads

`spawn`, `parallel for`, channels and atomics work in both modes:
the Purr Collector is thread-safe (generational + incremental
mark-sweep, per-thread precise shadow roots, bounded slices). Sending a borrow-containing
value over a channel is rejected
in `#strict` (the receiver may outlive the lender).

## What this is not

There is no colored-function split: a `#strict` function is an
ordinary function, callable from anywhere that may import it. The
color only flows one way — strictness can always be added file by
file, and a fully strict program pays for no runtime it didn't ask
for.
