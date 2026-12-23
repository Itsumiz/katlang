/* Vec statistics runtime for the LLVM backend (slice 18).
 *
 * One dispatch function over a scratch buffer of f64 keys in
 * receiver order (plain Vec<i64/f64> stats: elements as f64;
 * *By stats: closure keys as f64). Formulas, NaN/inf poisoning,
 * scaling and None conditions mirror katc.py's C codegen exactly
 * (C is the truth; this file only shares the primitives the C
 * backend inlines per method: shell sort, quantile interpolation,
 * Welford/Pebay moments, scaled share sums).
 *
 * op indexes llvm_backend.py's _STAT_OPS order. q is the
 * quantile/trimmed/winsorized argument, 0.5 for the rest.
 * *ok = 0 means the Kat result is None. Sorted ops sort buf in
 * place (it is caller scratch, never the receiver) and do not
 * touch it when the q/len precondition already fails, so the
 * caller may pass NULL then (the *By closure must not run).
 *
 * The IR in llvm_backend.py's _RUNTIME is generated from this
 * file; regenerate after editing:
 *   clang -O1 -fno-unroll-loops -fno-math-errno \
 *       -ffp-contract=off \
 *       -S -emit-llvm -o llvm_stats.ll llvm_stats.c
 * then strip target/attribute/metadata lines and parameter
 * attributes, and drop the llvm.sqrt declare _RUNTIME has. kat_log/kat_exp are katc.py's portable
 * implementations verbatim, so results match the C backend
 * bit for bit instead of libm's.
 */
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

double sqrt(double);

static double kat_sqrt(double v){ return sqrt(v); }
static double kat_log(double v){
    if (v != v || v < 0) return kat_sqrt(-1.0);
    if (v == 0){ uint64_t b = 0xfff0000000000000ULL; double r; memcpy(&r, &b, 8); return r; }
    uint64_t bits; memcpy(&bits, &v, 8);
    int e = (int)((bits >> 52) & 0x7ff) - 1023;
    if (e == 1024) return v; /* +inf */
    if (e == -1023){ /* subnormal: scale up, adjust */
        v *= 18446744073709551616.0; /* 2^64 */
        memcpy(&bits, &v, 8);
        e = (int)((bits >> 52) & 0x7ff) - 1023 - 64;
    }
    bits = (bits & 0x000fffffffffffffULL) | (1023ULL << 52);
    double m; memcpy(&m, &bits, 8); /* m in [1, 2) */
    if (m > 1.4142135623730951){ m *= 0.5; e += 1; }
    double z = (m - 1.0) / (m + 1.0), z2 = z * z, t = z, sum = 0.0;
    for (int i = 1; i <= 21; i += 2){ sum += t / (double)i; t *= z2; }
    return (double)e * 0.6931471805599453 + 2.0 * sum;
}
static double kat_exp(double v){
    if (v != v) return v;
    if (v > 709.782712893384){ uint64_t b = 0x7ff0000000000000ULL; double r; memcpy(&r, &b, 8); return r; }
    if (v < -745.1332191019411) return 0.0;
    double kd = v * 1.4426950408889634; /* v / ln2 */
    int64_t k = (int64_t)(kd >= 0 ? kd + 0.5 : kd - 0.5);
    double r = v - (double)k * 0.6931471803691238
                 - (double)k * 1.9082149292705877e-10;
    double sum = 1.0, t = 1.0;
    for (int i = 1; i <= 13; i++){ t *= r / (double)i; sum += t; }
    if (k > 1023) return sum * 8.98846567431158e307 * 2.0;
    if (k < -1022){ /* subnormal result: scale in two steps */
        uint64_t bits = (uint64_t)(k + 2045) << 52;
        double scale; memcpy(&scale, &bits, 8);
        return sum * scale * 2.2250738585072014e-308;
    }
    uint64_t bits = (uint64_t)(k + 1023) << 52;
    double scale; memcpy(&scale, &bits, 8);
    return sum * scale;
}

/* Shell sort ascending, exactly C's (NaN compares equal to all,
   so a NaN key can land anywhere; callers poison on kat_nan). */
static void kat_stat_sort(double* buf, int64_t n){
    for (int64_t gap = n / 2; gap > 0; gap /= 2)
        for (int64_t i = gap; i < n; i++){
            double t = buf[i];
            int64_t j = i;
            while (j >= gap && buf[j - gap] > t){
                buf[j] = buf[j - gap];
                j -= gap;
            }
            buf[j] = t;
        }
}

/* Linear interpolation at p*(n-1) over sorted buf (C's form). */
static double kat_stat_quantile(double* buf, int64_t n, double p){
    double pos = p * (double)(n - 1);
    int64_t lo = (int64_t)pos;
    double frac = pos - (double)lo;
    int64_t hi = lo + 1 < n ? lo + 1 : lo;
    return frac == 0.0 ? buf[lo]
                        : buf[lo] * (1.0 - frac) + buf[hi] * frac;
}

/* Value ratio Q(z)/Q(a) over sorted buf, scaled by the max so
   huge values cannot overflow (C's ratio-family form). */
static double kat_stat_ratio(double* buf, int64_t n, double a,
                             double z, int nan){
    double x = buf[n - 1];
    double qa = a * (double)(n - 1);
    double qz = z * (double)(n - 1);
    int64_t qi = (int64_t)qa;
    int64_t qj = (int64_t)qz;
    double qlo = x == 0.0 ? 0.0
        : (buf[qi] + (qa - (double)qi)
           * (buf[qi + (qi + 1 < n ? 1 : 0)] - buf[qi])) / x;
    double qhi = x == 0.0 ? 0.0
        : (buf[qj] + (qz - (double)qj)
           * (buf[qj + (qj + 1 < n ? 1 : 0)] - buf[qj])) / x;
    return nan || buf[0] < 0.0 || qlo != qlo || qhi != qhi
        ? kat_sqrt(-1.0)
        : qlo == 0.0 ? (qhi == 0.0 ? 0.0 : kat_exp(1000.0))
                     : qhi / qlo;
}

/* Share sum of the k smallest / k largest, scaled by max. */
static double kat_stat_share(double* buf, int64_t n, int64_t k,
                             int top){
    double x = buf[n - 1];
    double s = 0.0;
    int64_t start = top ? n - k : 0;
    for (int64_t i = start; i < start + k; i++)
        s += x == 0.0 ? 0.0 : buf[i] / x;
    return s;
}

double kat_llvm_stat(int64_t op, double* buf, int64_t n,
                     double q, int64_t* ok){
    /* Moment family (ops 0-9, 18, 19): receiver order, no sort. */
    if (op <= 9 || op == 18 || op == 19){
        int sample = op == 3 || op == 4 || op == 19;
        *ok = n > (sample ? 1 : 0);
        if (op == 0){ /* avg: incremental mean, no sum overflow */
            double out = 0.0;
            for (int64_t i = 0; i < n; i++)
                out += (buf[i] - out) / (double)(i + 1);
            return out;
        }
        if (op == 7){ /* geometricMean */
            double out = 0.0;
            int bad = 0, zero = 0, inf = 0;
            int64_t cnt = 0;
            for (int64_t i = 0; i < n; i++){
                double x = buf[i];
                if (x != x || x < 0.0) bad = 1;
                else if (x == 0.0) zero = 1;
                else if (x > 1.7976931348623157e308) inf = 1;
                else { cnt++; out += (kat_log(x) - out)
                                      / (double)cnt; }
            }
            return bad || (zero && inf) ? kat_sqrt(-1.0)
                 : zero ? 0.0 : inf ? kat_exp(1000.0)
                 : kat_exp(out);
        }
        if (op == 8){ /* harmonicMean */
            double rec = 0.0;
            for (int64_t i = 0; i < n; i++) rec += 1.0 / buf[i];
            return (double)n / rec;
        }
        if (op == 9){ /* rms, scaled by running max |x| */
            double m = 0.0, s = 0.0;
            int bad = 0, inf = 0;
            for (int64_t i = 0; i < n; i++){
                double x = buf[i];
                double a = x < 0.0 ? -x : x;
                if (x != x) bad = 1;
                else if (a > 1.7976931348623157e308) inf = 1;
                else if (a > m){
                    double r = m / a;
                    s = s * r * r + 1.0;
                    m = a;
                } else if (m > 0.0){
                    double r = x / m;
                    s += r * r;
                }
            }
            return bad ? kat_sqrt(-1.0)
                 : inf ? kat_sqrt(1.0) / 0.0
                 : m == 0.0 ? 0.0
                 : m * kat_sqrt(s / (double)n);
        }
        /* Welford mean/M2, Pebay M3/M4 when skewness/kurtosis. */
        double mean = 0.0, m2 = 0.0, m3 = 0.0, m4 = 0.0;
        for (int64_t i = 0; i < n; i++){
            double x = buf[i];
            if (op == 5 || op == 6){
                double d = x - mean;
                double dn = d / (double)(i + 1);
                double term = d * dn * (double)i;
                mean += dn;
                m4 += term * dn * dn
                          * ((double)i * (double)i
                             - (double)i + 1.0)
                      + 6.0 * dn * dn * m2 - 4.0 * dn * m3;
                m3 += term * dn * (double)(i - 1)
                      - 3.0 * dn * m2;
                m2 += term;
            } else {
                double d = x - mean;
                mean += d / (double)(i + 1);
                m2 += d * (x - mean);
            }
        }
        switch (op){
        case 1: return m2 / (double)n;                    /* variance */
        case 2: return kat_sqrt(m2 / (double)n);          /* stddev */
        case 3: return m2 / (double)(n - 1);              /* sampleVariance */
        case 4: return kat_sqrt(m2 / (double)(n - 1));    /* sampleStddev */
        case 5: return m2 == 0.0 ? 0.0                    /* skewness */
                    : kat_sqrt((double)n) * m3
                          / (m2 * kat_sqrt(m2));
        case 6: return m2 == 0.0 ? 0.0                    /* kurtosis */
                    : (double)n * m4 / (m2 * m2) - 3.0;
        case 18: return m2 == 0.0 ? 0.0                   /* coefficientOfVariation */
                    : kat_sqrt(m2 / (double)n)
                          / (mean < 0.0 ? -mean : mean);
        default: return kat_sqrt(m2 / (double)(n - 1)     /* standardError */
                                 / (double)n);
        }
    }

    /* Sorted family: precondition first, buf untouched if it
       fails (caller may not have collected keys at all). */
    int trim = op == 16 || op == 17;
    int okv = n > 0 && q >= 0.0 && (trim ? q < 0.5 : q <= 1.0);
    *ok = okv;
    if (!okv) return 0.0;
    int nan = 0;
    for (int64_t i = 0; i < n; i++)
        if (buf[i] != buf[i]) nan = 1;
    kat_stat_sort(buf, n);
    double nanv = kat_sqrt(-1.0);

    switch (op){
    case 10: case 11: /* median / quantile */
        return nan ? nanv : kat_stat_quantile(buf, n, q);
    case 13: { /* mode: longest run, first wins ties */
        double best = buf[0];
        int64_t brun = 1, run = 1;
        for (int64_t i = 1; i < n; i++){
            if (buf[i] == buf[i - 1]) run++;
            else {
                if (run > brun){ brun = run; best = buf[i - 1]; }
                run = 1;
            }
        }
        if (run > brun) best = buf[n - 1];
        return nan ? nanv : best;
    }
    case 14: { /* mad: median of |x - median| */
        double med = kat_stat_quantile(buf, n, 0.5);
        for (int64_t i = 0; i < n; i++){
            double dv = buf[i] - med;
            buf[i] = dv < 0.0 ? -dv : dv;
        }
        kat_stat_sort(buf, n);
        return nan ? nanv : kat_stat_quantile(buf, n, 0.5);
    }
    case 15: /* range */
        return nan ? nanv : buf[n - 1] - buf[0];
    case 16: { /* trimmedMean */
        int64_t k = (int64_t)(q * (double)n);
        double tm = 0.0;
        for (int64_t i = k; i < n - k; i++)
            tm += (buf[i] - tm) / (double)(i - k + 1);
        return nan ? nanv : tm;
    }
    case 17: { /* winsorizedMean */
        int64_t k = (int64_t)(q * (double)n);
        double wlo = buf[k], whi = buf[n - 1 - k], wm = 0.0;
        for (int64_t i = 0; i < n; i++){
            double wv = buf[i] < wlo ? wlo
                      : buf[i] > whi ? whi : buf[i];
            wm += (wv - wm) / (double)(i + 1);
        }
        return nan ? nanv : wm;
    }
    case 24: /* midrange */
        return nan ? nanv : buf[0] / 2.0 + buf[n - 1] / 2.0;
    case 25: { /* meanAbsoluteDeviation */
        double mm = 0.0, md = 0.0;
        for (int64_t i = 0; i < n; i++)
            mm += (buf[i] - mm) / (double)(i + 1);
        for (int64_t i = 0; i < n; i++){
            double dv = buf[i] - mm;
            double av = dv < 0.0 ? -dv : dv;
            md += (av - md) / (double)(i + 1);
        }
        return nan ? nanv : md;
    }
    case 26: { /* giniCoefficient */
        double x = buf[n - 1], gs = 0.0, gw = 0.0;
        for (int64_t i = 0; i < n; i++){
            double gv = x == 0.0 ? 0.0 : buf[i] / x;
            gs += gv;
            gw += (double)(i + 1) * gv;
        }
        double gr = gs == 0.0 ? 0.0
            : 2.0 * gw / ((double)n * gs)
                  - ((double)n + 1.0) / (double)n;
        return nan || buf[0] < 0.0 ? nanv : gr < 0.0 ? 0.0 : gr;
    }
    case 27: case 28: case 29: case 30: case 32: {
        /* herfindahl / shannon / theil / hoover / atkinson:
           shares scaled by max, summed in sorted order. */
        double x = buf[n - 1], s = 0.0;
        for (int64_t i = 0; i < n; i++)
            s += x == 0.0 ? 0.0 : buf[i] / x;
        if (op == 27){ /* herfindahlIndex */
            double hh = 0.0;
            for (int64_t i = 0; i < n; i++){
                double hp = s == 0.0 ? 0.0 : (buf[i] / x) / s;
                hh += hp * hp;
            }
            return nan || buf[0] < 0.0 ? nanv : hh;
        }
        if (op == 28){ /* shannonEntropy */
            double eh = 0.0;
            for (int64_t i = 0; i < n; i++){
                double ep = s == 0.0 ? 0.0 : (buf[i] / x) / s;
                if (ep > 0.0) eh -= ep * kat_log(ep);
            }
            return nan || buf[0] < 0.0 || s != s ? nanv : eh;
        }
        if (op == 29){ /* theilIndex */
            double tt = 0.0;
            for (int64_t i = 0; i < n; i++){
                double tr = s == 0.0 ? 0.0
                    : (double)n * (buf[i] / x) / s;
                if (tr > 0.0) tt += tr * kat_log(tr);
            }
            return nan || buf[0] < 0.0 || s != s ? nanv
                 : tt < 0.0 ? 0.0 : tt / (double)n;
        }
        if (op == 30){ /* hooverIndex */
            double om = s / (double)n, oh = 0.0;
            for (int64_t i = 0; i < n; i++){
                double od = (x == 0.0 ? 0.0 : buf[i] / x) - om;
                oh += od < 0.0 ? -od : od;
            }
            return nan || buf[0] < 0.0 || s != s ? nanv
                 : s == 0.0 ? 0.0 : 0.5 * oh / s;
        }
        /* atkinsonIndex (epsilon = 0.5) */
        double aka = 0.0;
        for (int64_t i = 0; i < n; i++)
            aka += s == 0.0 ? 0.0
                   : kat_sqrt((double)n * (buf[i] / x) / s);
        aka /= (double)n;
        return nan || buf[0] < 0.0 || s != s ? nanv
             : s == 0.0 ? 0.0
             : 1.0 - aka * aka < 0.0 ? 0.0 : 1.0 - aka * aka;
    }
    case 31: case 33: case 34: { /* palma / quintile / decile share ratio */
        int64_t kt, kb;
        if (op == 31){ kt = n / 10; kb = n * 2 / 5; }
        else if (op == 33){ kt = n / 5; kb = n / 5; }
        else { kt = n / 10; kb = n / 10; }
        if (kt < 1) kt = 1;
        if (kb < 1) kb = 1;
        double pa = kat_stat_share(buf, n, kb, 0);
        double pz = kat_stat_share(buf, n, kt, 1);
        return nan || buf[0] < 0.0 || pa != pa || pz != pz
            ? nanv
            : pa == 0.0 ? (pz == 0.0 ? 0.0 : kat_exp(1000.0))
                        : pz / pa;
    }
    default: break;
    }

    /* Quantile-pair family: q1 = Q(a), q3 = Q(z), some with the
       median. a/z and the combining formula per op, exactly C. */
    double a, z;
    switch (op){
    case 12: case 20: case 21: case 22: case 36: case 38:
    case 39: /* iqr midhinge trimean bowley quartileRatio
                quartileDispersion quartileDeviation */
        a = 0.25; z = 0.75; break;
    case 23: case 35: case 37: case 40: case 41: case 42:
        a = 0.1; z = 0.9; break;  /* kelly p90p10 interdecile
                                     decileDispersion/Deviation
                                     middecile */
    case 43: case 44: case 45: case 46:
        a = 0.2; z = 0.8; break;  /* midquintile quintileDeviation
                                     quintileDispersion
                                     interquintileRange */
    case 47: case 48: case 49: case 50: case 51:
        a = 0.05; z = 0.95; break; /* interpercentileRange
                                      percentileDeviation/Dispersion
                                      midpercentile percentileRatio */
    case 52: a = 0.125; z = 0.875; break;              /* octileRatio */
    case 53: a = 0.16666666666666666; z = 0.8333333333333334; break;
    case 54: a = 0.14285714285714285; z = 0.8571428571428571; break;
    default: a = 0.1111111111111111; z = 0.8888888888888888; break;
    }
    /* Value-ratio ops use the scaled interpolation form. */
    if (op == 35 || op == 36 || op >= 51)
        return kat_stat_ratio(buf, n, a, z, nan);
    double q1 = kat_stat_quantile(buf, n, a);
    double q3 = kat_stat_quantile(buf, n, z);
    switch (op){
    case 12: case 37: case 46: case 47: /* iqr / inter*Range */
        return nan ? nanv : q3 - q1;
    case 20: case 42: case 43: case 50: /* midhinge / mid* */
        return nan ? nanv : q1 / 2.0 + q3 / 2.0;
    case 39: case 41: case 44: case 48: /* *Deviation */
        return nan ? nanv : q3 / 2.0 - q1 / 2.0;
    case 38: case 40: case 45: case 49: /* *Dispersion */
        if (!nan && q3 + q1 == 0.0) *ok = 0;
        return nan ? nanv : (q3 - q1) / (q3 + q1);
    case 21: { /* trimean */
        double med = kat_stat_quantile(buf, n, 0.5);
        return nan ? nanv
             : q1 / 4.0 + med / 2.0 + q3 / 4.0;
    }
    default: { /* bowleySkewness / kellySkewness */
        double med = kat_stat_quantile(buf, n, 0.5);
        if (!nan && q3 == q1) *ok = 0;
        return nan ? nanv
             : ((q3 - med) - (med - q1)) / (q3 - q1);
    }
    }
}
