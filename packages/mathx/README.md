# mathx

Extra math for [Kat](../../README.md), beyond the builtins
(`min`/`max`/`abs`/`sqrt`/`floor`/`ceil`/`round`/`trunc`/`toI64`/`toF64`
already exist, so they are not re-wrapped here).

## Usage

```sh
katpkg add mathx
```

```kat
#strict
import "kat_modules/mathx/mathx.kat";

fn main() {
    println(mxClampI64(150, 0, 100));       // 100
    println(mxLerp(0.0, 10.0, 0.3));         // 3.0
    println(mxGcd(1071, 462));               // 21
    println(mxIsPrime(104729));             // true
    println(mxPi);                          // 3.141592654
    println(mxApproxEq(0.1 + 0.2, 0.3));    // true (eps optional)
    println(mxRandomRange(1, 6));           // dice roll
}
```

All public names are prefixed `mx` because Kat imports are a flat
namespace. The package has no `#strict`/`#nonstrict` directive, so it
inherits your root file's mode and works in both. The whole API is
`pub`, so the package surface is explicit.

## API

| function | notes |
|---|---|
| `mxPi` `mxTau` `mxE` | `pub const` f64 constants |
| `mxClampI64(x, lo, hi)` `mxClampF64(x, lo, hi)` | bounds swapped if given backwards |
| `mxClamp01(x)` | clamp to `[0.0, 1.0]` |
| `mxLerp(a, b, t)` | `t` not clamped — extrapolates |
| `mxInverseLerp(a, b, x)` | where `x` sits between `a` and `b`; `0.0` if `a == b` |
| `mxMapRange(x, in_lo, in_hi, out_lo, out_hi)` | rescale between ranges |
| `mxSmoothstep(edge0, edge1, x)` `mxSmootherstep(edge0, edge1, x)` | clamped 0→1 easing across the edges (reversed edges ease 1→0; equal edges = step) |
| `mxBetweenI64(x, lo, hi)` `mxBetweenF64(x, lo, hi)` | inclusive |
| `mxSignI64(x)` `mxSignF64(x)` | `-1` / `0` / `1` (NaN → `0.0`) |
| `mxIsEven(x)` `mxIsOdd(x)` | |
| `mxGcd(a, b)` | always ≥ 0; `mxGcd(0, 0) == 0` |
| `mxLcm(a, b)` | `0` if either input is `0` |
| `mxPowI64(base, exp)` | negative `exp` → `0`; overflow wraps |
| `mxPowF64(base, exp)` | negative `exp` → reciprocal |
| `mxFactorial(n)` | exact to 20!, wraps after; asserts `n >= 0` |
| `mxIsPrime(n)` | trial division to √n |
| `mxFib(n)` | iterative; exact to `mxFib(92)`; asserts `n >= 0` |
| `mxLog2Floor(n)` | highest set bit position; `-1` for `n <= 0` |
| `mxModEuclid(a, b)` `mxDivEuclid(a, b)` | sign follows `b`; panic on `b == 0` |
| `mxDegToRad(deg)` `mxRadToDeg(rad)` | |
| `mxHypot(a, b)` `mxDistance(x1, y1, x2, y2)` | no overflow scaling |
| `mxRoundPlaces(x, places)` | half away from zero; negative places ok |
| `mxApproxEq(a, b, eps = 0.000001)` | `\|a - b\| <= eps`; eps optional |
| `mxSumF64(xs)` | `0.0` for empty |
| `mxMeanF64(xs)` `mxMedianF64(xs)` | `Option<f64>`, `None` for empty; median sorts a copy, input untouched |
| `mxVarianceF64(xs)` `mxStdDevF64(xs)` | population variance (÷n); `None` for empty |
| `mxPercentileF64(xs, p)` | linear interpolation (numpy default); `p` clamped 0–100, `p50` = median; `None` for empty |
| `mxRangeF64(xs)` | `max - min`; `None` for empty |
| `mxWeightedMeanF64(xs, weights)` | `sum(x*w)/sum(w)`; `None` for empty, length mismatch, or zero total weight |
| `mxIqrF64(xs)` | `p75 - p25`, outlier-robust spread; `None` for empty |
| `mxRandomRange(lo, hi)` | inclusive both ends |
| `mxRandomF64()` | `[0.0, 1.0)`, 2⁻³¹ granularity |

## Limits

- `i64` overflow wraps, like all Kat arithmetic (`mxFactorial(21)`,
  `mxFib(93)`, huge `mxPowI64`/`mxLcm` results wrap silently).
- Random uses the `randomI64` OS builtin: on **WASM it is stubbed**
  and returns `lo`, so `mxRandomRange`/`mxRandomF64` are
  deterministic there. Everything else is pure math and works
  identically on native and WASM.
- Kat warns `W_UNUSED_FN` for package functions your program doesn't
  call. That's harmless noise until Kat grows visibility/`pub`;
  don't use `--deny-warnings` with packages yet.

## Files

- `mathx.kat` — the package
- `example.kat` — runnable demo: `katc run packages/mathx/example.kat`
- `test_mathx.kat` — asserts for every function:
  `katc run packages/mathx/test_mathx.kat`
