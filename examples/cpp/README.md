# Kat + C++ libraries 🐾

Kat can use C++ libraries — not just C. `katbind` reads a `.purr`
spec, generates an `extern "C"` C++ shim (templates instantiated
concretely there) plus Kat bindings, compiles the shim with
g++/clang++, and links it into your Kat binary.

```sh
katbind build examples/cpp/stdcxx.purr examples/cpp/main.kat -o /tmp/cpp-demo
/tmp/cpp-demo
# std::vector squares sum = 55 (len 5)
# hello from std::string, via Kat (len 31)
# std::unordered_map[kaity] = 100
# std::hypot(3, 4) = 5.0
```

That's real libstdc++: `std::vector<int64_t>`, `std::string`,
`std::unordered_map<std::string, int64_t>`, `std::hypot`, created,
used, and freed from Kat (`defer int_vec_free(v)`).

## Writing a spec for your own C++ lib

```text
lib mylib
header <mylib.hpp>
link mylib
link stdc++

class Widget = mylib::Widget
  ctor new(title: &str)
  dtor free()
  fn resize(self, w: i64, h: i64) -> void = resize
  fn title(self) -> str = title_cstr

fn mylib_version() -> str = mylib::version_cstr
```

`katbind gen mylib.purr` emits `mylib_shim.cpp` + `mylib.kat`;
`katbind build mylib.purr main.kat -o app` does the whole dance.

## Honest limits

- No direct template import: instantiate concrete types in the spec
  (`std::vector<int64_t>`), which is exactly what the shim does.
- Exceptions never cross the boundary: shim functions are
  try/catch-wrapped; a throw prints to stderr and returns zero/null.
- Handles are opaque `i64` pointers; freeing is manual (`defer`).
- Returned `str` lives in a thread-local buffer — concat (`+ ""`)
  to keep your own copy past the next call.
- No callbacks into Kat, no struct-by-value, no iterators/references.
  Wrap the slice of the API you actually need; that's the C++ way too.
