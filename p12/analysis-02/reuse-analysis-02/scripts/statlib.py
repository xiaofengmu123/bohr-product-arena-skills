#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯标准库统计计算库（statlib）。

用途：为"统计分析与结果解读" Skill 提供确定性、可复现的统计量、假设检验、
效应量与置信区间实现。所有函数只依赖 Python 标准库（math/statistics），
不依赖 numpy/scipy；运行时若可用 scientific-python，可用于交叉核对 p 值。

约定：
- 输出均为 dict，包含 method 字段说明口径；数值用 float。
- 概率分布用常规不完全 Beta / 不完全 Gamma 连分式（Numerical Recipes 形式），
  精度对科研常用样本量足够（相对误差约 1e-8~1e-10）。
- 所有对 n 的要求由调用方保证（n>=2），本模块对退化输入返回 None 或抛出
  带明确信息的 ValueError，由上层捕获并写入 uncertainties。
"""

from __future__ import annotations

import math

# ---------------------------------------------------------------- 基础分布

def normal_cdf(x: float) -> float:
    """标准正态累积分布函数。"""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def normal_ppf(p: float) -> float:
    """标准正态分位数（逆 CDF），二分法求根，精度约 1e-12。"""
    if p <= 0.0 or p >= 1.0:
        raise ValueError("normal_ppf: p must be in (0,1)")
    lo, hi = -10.0, 10.0
    while normal_cdf(hi) < p:
        lo, hi = hi, hi * 2.0
    while normal_cdf(lo) > p:
        lo, hi = lo * 2.0, lo
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if normal_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _betacf(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 的连分式核心（Numerical Recipes betacf）。"""
    MAXIT = 300
    EPS = 3.0e-14
    FPMIN = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        dele = d * c
        h *= dele
        if abs(dele - 1.0) < EPS:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """正则化不完全 Beta 函数 I_x(a,b)。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                  + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_two_sided_p(t: float, df: float) -> float:
    """t 分布双尾 p 值，t 取绝对值。"""
    t = abs(t)
    x = df / (df + t * t)
    return betainc(df / 2.0, 0.5, x)


def t_cdf(t: float, df: float) -> float:
    """t 分布累积分布函数。"""
    if t < 0:
        return 0.5 * t_two_sided_p(t, df)
    return 1.0 - 0.5 * t_two_sided_p(t, df)


def t_ppf(p: float, df: float) -> float:
    """t 分布分位数（p 为累计概率），二分法。"""
    if p <= 0.0 or p >= 1.0:
        raise ValueError("t_ppf: p must be in (0,1)")
    lo, hi = 0.0, 1.0
    while t_cdf(hi, df) < p:
        lo, hi = hi, hi * 2.0
    for _ in range(120):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _gser(a: float, x: float) -> float:
    """不完全 Gamma 下级 P(a,x) 的级数。"""
    if x <= 0.0:
        return 0.0
    ap = a
    summ = 1.0 / a
    dele = summ
    for _ in range(300):
        ap += 1.0
        dele *= x / ap
        summ += dele
        if abs(dele) < abs(summ) * 1.0e-14:
            break
    return summ * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gcf(a: float, x: float) -> float:
    """不完全 Gamma 上级 Q(a,x) 的连分式。"""
    gold = 0.0
    fac = 1.0
    b1 = 1.0
    b0 = 0.0
    a0 = 1.0
    gln = math.lgamma(a)
    a1 = x
    for n in range(1, 300):
        an = float(n)
        ana = an - a
        a0 = (a1 + a0 * ana) * fac
        b0 = (b1 + b0 * ana) * fac
        anf = an * fac
        a1 = x * a0 + anf * a1
        b1 = x * b0 + anf * b1
        if a1 != 0.0:
            fac = 1.0 / a1
            g = b1 * fac
            if abs((g - gold) / g) < 1.0e-14:
                return math.exp(-x + a * math.log(x) - gln) * g
            gold = g
    return math.exp(-x + a * math.log(x) - gln) * g


def gammaincc(a: float, x: float) -> float:
    """正则化不完全 Gamma 上级 Q(a,x)。"""
    if x < a + 1.0:
        return 1.0 - _gser(a, x)
    return _gcf(a, x)


def chi2_p(chi2: float, k: float) -> float:
    """卡方分布右尾 p 值 = P(X > chi2)。"""
    if chi2 < 0:
        return 1.0
    return gammaincc(k / 2.0, chi2 / 2.0)


def f_p(F: float, d1: float, d2: float) -> float:
    """F 分布右尾 p 值 = P(X > F)。"""
    if F <= 0.0:
        return 1.0
    x = d1 * F / (d1 * F + d2)
    return 1.0 - betainc(d1 / 2.0, d2 / 2.0, x)


# ---------------------------------------------------------------- 描述统计

def quantile(sorted_vals, q: float) -> float:
    """线性插值分位数（type 7，与 numpy.quantile/R 默认一致）。"""
    n = len(sorted_vals)
    if n == 0:
        raise ValueError("quantile: empty sequence")
    if n == 1:
        return sorted_vals[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def describe(values) -> dict:
    """单变量描述统计。返回 dict；空/非数值列返回 None。"""
    xs = [float(v) for v in values]
    n = len(xs)
    if n == 0:
        return None
    mean = sum(xs) / n
    if n == 1:
        return {"n": 1, "mean": mean, "median": mean, "sd": None, "variance": None,
                "min": mean, "max": mean, "q1": mean, "q3": mean, "iqr": 0.0,
                "skewness": None, "kurtosis": None, "method": "single observation"}
    srt = sorted(xs)
    median = quantile(srt, 0.5)
    q1 = quantile(srt, 0.25)
    q3 = quantile(srt, 0.75)
    # 样本方差（除以 n-1）
    var = sum((x - mean) ** 2 for x in xs) / (n - 1)
    sd = math.sqrt(var)
    # 中心矩（population moments，用于 skew/kurtosis，与 scipy 口径一致）
    m2 = sum((x - mean) ** 2 for x in xs) / n
    m3 = sum((x - mean) ** 3 for x in xs) / n
    m4 = sum((x - mean) ** 4 for x in xs) / n
    g1 = m3 / m2 ** 1.5 if m2 > 0 else 0.0
    skew = math.sqrt(n * (n - 1)) / (n - 2) * g1 if n > 2 else None
    g2 = m4 / m2 ** 2 - 3.0 if m2 > 0 else 0.0
    kurt = ((n - 1) * ((n + 1) * g2 + 6.0)) / ((n - 2) * (n - 3)) if n > 3 else None
    return {"n": n, "mean": mean, "median": median, "sd": sd, "variance": var,
            "min": srt[0], "max": srt[-1], "q1": q1, "q3": q3, "iqr": q3 - q1,
            "skewness": skew, "kurtosis": kurt, "method": "type-7 quantiles, sample sd (n-1)"}


def mean_ci(values, alpha: float = 0.05) -> dict:
    """均值的 t 分布置信区间。"""
    xs = [float(v) for v in values]
    n = len(xs)
    if n < 2:
        return {"n": n, "mean": (xs[0] if n == 1 else None), "ci_lo": None,
                "ci_hi": None, "alpha": alpha, "method": "n<2 不可估计"}
    mean = sum(xs) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1))
    se = sd / math.sqrt(n)
    tcrit = t_ppf(1.0 - alpha / 2.0, n - 1)
    return {"n": n, "mean": mean, "sd": sd, "se": se, "ci_lo": mean - tcrit * se,
            "ci_hi": mean + tcrit * se, "alpha": alpha, "method": "t 分布均值 CI"}


def wilson_prop(k: int, n: int, alpha: float = 0.05) -> dict:
    """二项比例的 Wilson 置信区间。"""
    if n <= 0:
        return {"n": n, "p": None, "ci_lo": None, "ci_hi": None, "method": "n<=0 不可估计"}
    z = normal_ppf(1.0 - alpha / 2.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return {"n": n, "p": p, "ci_lo": center - half, "ci_hi": center + half,
            "alpha": alpha, "method": "Wilson 比例 CI"}


# ---------------------------------------------------------------- 正态性与方差齐性

def shapiro_francia(values) -> dict:
    """Shapiro-Francia 正态性近似（用期望正态次序统计量）。返回 W 与辅助统计量。

    注意：这是 Shapiro-Francia 近似，不是完整 Shapiro-Wilk；精确 p 值需要
    scipy.stats.shapiro。W 越接近 1 越正态；小样本下 W 的临界值见参考清单。
    """
    xs = sorted(float(v) for v in values)
    n = len(xs)
    if n < 3 or n > 5000:
        return {"W": None, "n": n, "method": "Shapiro-Francia 需 3<=n<=5000"}
    mean = sum(xs) / n
    m = [normal_ppf((i + 1 - 0.375) / (n + 0.25)) for i in range(n)]
    sxx = sum((x - mean) ** 2 for x in xs)
    smm = sum(v * v for v in m)
    if sxx <= 0.0 or smm <= 0.0:
        return {"W": None, "n": n, "method": "方差为 0，无法评估正态性"}
    num = sum(mi * xi for mi, xi in zip(m, xs)) ** 2
    W = num / (sxx * smm)
    d = describe(xs)
    return {"W": W, "n": n, "skewness": d["skewness"], "kurtosis": d["kurtosis"],
            "method": "Shapiro-Francia 近似（精确 p 需 scipy.stats.shapiro）"}


def levene_brown_forsythe(*groups) -> dict:
    """Brown-Forsythe 方差齐性检验（基于组内中位数绝对离差，比 Levene 稳健）。"""
    groups = [g for g in groups if g]
    k = len(groups)
    if k < 2:
        return {"W": None, "p": None, "method": "组数<2 不可检验"}
    zs = []
    labels = []
    for gi, g in enumerate(groups):
        g = [float(v) for v in g]
        med = sorted(g)[len(g) // 2]
        for v in g:
            zs.append(abs(v - med))
            labels.append(gi)
    N = len(zs)
    grand = sum(zs) / N
    sst = sum((z - grand) ** 2 for z in zs)
    ssw = 0.0
    ssb = 0.0
    for gi in range(k):
        idx = [i for i, l in enumerate(labels) if l == gi]
        ni = len(idx)
        mi = sum(zs[i] for i in idx) / ni
        ssw += sum((zs[i] - mi) ** 2 for i in idx)
        ssb += ni * (mi - grand) ** 2
    if ssw <= 0.0:
        return {"W": None, "p": None, "method": "组内绝对离差方差为 0"}
    df1 = k - 1
    df2 = N - k
    W = (ssb / df1) / (ssw / df2)
    return {"W": W, "df1": df1, "df2": df2, "p": f_p(W, df1, df2), "n": N,
            "method": "Brown-Forsythe（中位数绝对离差）"}


# ---------------------------------------------------------------- 两组比较

def _welch_ttest(a, b) -> dict:
    a = [float(v) for v in a]
    b = [float(v) for v in b]
    n1, n2 = len(a), len(b)
    m1 = sum(a) / n1
    m2 = sum(b) / n2
    v1 = sum((x - m1) ** 2 for x in a) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in b) / (n2 - 1)
    se = math.sqrt(v1 / n1 + v2 / n2)
    t = (m1 - m2) / se if se > 0 else 0.0
    df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
    return {"t": t, "df": df, "p": t_two_sided_p(t, df), "mean1": m1, "mean2": m2,
            "sd1": math.sqrt(v1), "sd2": math.sqrt(v2), "n1": n1, "n2": n2, "se": se}


def _student_ttest(a, b) -> dict:
    a = [float(v) for v in a]
    b = [float(v) for v in b]
    n1, n2 = len(a), len(b)
    m1 = sum(a) / n1
    m2 = sum(b) / n2
    s1 = sum((x - m1) ** 2 for x in a)
    s2 = sum((x - m2) ** 2 for x in b)
    sp = math.sqrt((s1 + s2) / (n1 + n2 - 2))
    se = sp * math.sqrt(1.0 / n1 + 1.0 / n2)
    t = (m1 - m2) / se if se > 0 else 0.0
    df = n1 + n2 - 2
    return {"t": t, "df": df, "p": t_two_sided_p(t, df), "mean1": m1, "mean2": m2,
            "sd1": math.sqrt(s1 / (n1 - 1)), "sd2": math.sqrt(s2 / (n2 - 1)),
            "n1": n1, "n2": n2, "se": se, "pooled_sd": sp}


def ttest_ind(a, b, welch: bool = True) -> dict:
    """两独立样本 t 检验。welch=True 用 Welch（不要求方差齐）；否则 Student。"""
    if len(a) < 2 or len(b) < 2:
        return {"t": None, "df": None, "p": None, "method": "组内 n<2 不可检验"}
    res = _welch_ttest(a, b) if welch else _student_ttest(a, b)
    res["method"] = "Welch t（不要求方差齐）" if welch else "Student t（假定方差齐）"
    res["alternative"] = "two-sided"
    return res


def _ranks_with_ties(values):
    """返回 (平均秩列表, tie 修正量 sum(t^3-t))。"""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    tie_corr = 0
    i = 0
    n = len(values)
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + 1 + j + 1) / 2.0  # 平均秩（1-based）
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        t = j - i + 1
        if t > 1:
            tie_corr += t ** 3 - t
        i = j + 1
    return ranks, tie_corr


def mannwhitney_u(a, b) -> dict:
    """Mann-Whitney U 检验（双尾，正态近似 + 连续校正 + 并列修正）。"""
    if len(a) == 0 or len(b) == 0:
        return {"U": None, "p": None, "method": "组为空不可检验"}
    n1, n2 = len(a), len(b)
    combined = list(a) + list(b)
    ranks, tie_corr = _ranks_with_ties(combined)
    r1 = sum(ranks[:n1])
    u1 = r1 - n1 * (n1 + 1) / 2.0
    u2 = n1 * n2 - u1
    U = min(u1, u2)
    N = n1 + n2
    mu = n1 * n2 / 2.0
    sd = math.sqrt(n1 * n2 / 12.0 * ((N + 1) - tie_corr / (N * (N - 1))))
    z = (U - mu) / sd if sd > 0 else 0.0
    zc = (abs(U - mu) - 0.5) / sd if sd > 0 else 0.0
    p = 2.0 * (1.0 - normal_cdf(abs(zc)))
    return {"U": U, "U1": u1, "U2": u2, "z": zc, "p": p, "n1": n1, "n2": n2,
            "method": "Mann-Whitney U（正态近似，小样本精确 p 建议 scipy 复核）"}


# ---------------------------------------------------------------- 多组比较

def anova_oneway(*groups) -> dict:
    """单因素 ANOVA。返回 F、p、eta^2、omega^2。"""
    groups = [g for g in groups if g]
    k = len(groups)
    if k < 2:
        return {"F": None, "p": None, "method": "组数<2 不可检验"}
    allv = []
    for g in groups:
        allv.extend(float(v) for v in g)
    N = len(allv)
    grand = sum(allv) / N
    ssb = 0.0
    ssw = 0.0
    for g in groups:
        m = sum(float(v) for v in g) / len(g)
        ssb += len(g) * (m - grand) ** 2
        ssw += sum((float(v) - m) ** 2 for v in g)
    sst = ssb + ssw
    if ssw <= 0.0:
        return {"F": None, "p": None, "method": "组内平方和为 0"}
    df1 = k - 1
    df2 = N - k
    msw = ssw / df2
    F = (ssb / df1) / msw
    eta2 = ssb / sst if sst > 0 else 0.0
    omega2 = (ssb - df1 * msw) / (sst + msw) if (sst + msw) > 0 else 0.0
    return {"F": F, "df1": df1, "df2": df2, "p": f_p(F, df1, df2), "n": N,
            "k": k, "ss_between": ssb, "ss_within": ssw, "ss_total": sst,
            "eta_squared": eta2, "omega_squared": omega2,
            "method": "单因素 ANOVA（eta^2 与 omega^2）"}


def kruskal_wallis(*groups) -> dict:
    """Kruskal-Wallis H 检验（含并列修正，卡方近似）。"""
    groups = [g for g in groups if g]
    k = len(groups)
    if k < 2:
        return {"H": None, "p": None, "method": "组数<2 不可检验"}
    allv = []
    for g in groups:
        allv.extend(float(v) for v in g)
    N = len(allv)
    ranks, tie_corr = _ranks_with_ties(allv)
    H = 0.0
    idx = 0
    for g in groups:
        ri = sum(ranks[idx:idx + len(g)])
        H += ri * ri / len(g)
        idx += len(g)
    H = 12.0 / (N * (N + 1)) * H - 3.0 * (N + 1)
    correction = 1.0 - tie_corr / (N ** 3 - N) if N > 1 else 1.0
    H = H / correction if correction > 0 else H
    return {"H": H, "df": k - 1, "p": chi2_p(H, k - 1), "n": N, "k": k,
            "tie_correction": correction, "method": "Kruskal-Wallis H（卡方近似）"}


# ---------------------------------------------------------------- 分类数据

def chi2_contingency(table, yates: bool = True) -> dict:
    """独立性卡方检验（2x2 默认 Yates 校正）。table 为行列表的列表。"""
    rows = len(table)
    cols = len(table[0]) if rows else 0
    if rows < 2 or cols < 2:
        return {"chi2": None, "p": None, "method": "需至少 2x2 列联表"}
    rowsum = [sum(r) for r in table]
    colsum = [sum(table[i][j] for i in range(rows)) for j in range(cols)]
    N = sum(rowsum)
    chi2 = 0.0
    for i in range(rows):
        for j in range(cols):
            e = rowsum[i] * colsum[j] / N if N else 0.0
            o = table[i][j]
            if e <= 0.0:
                continue
            diff = abs(o - e)
            if yates and rows == 2 and cols == 2:
                diff = max(0.0, diff - 0.5)
            chi2 += diff * diff / e
    df = (rows - 1) * (cols - 1)
    cramers_v = math.sqrt(chi2 / (N * min(rows - 1, cols - 1))) if N and min(rows - 1, cols - 1) > 0 else 0.0
    return {"chi2": chi2, "df": df, "p": chi2_p(chi2, df), "n": N,
            "cramers_v": cramers_v, "yates": yates and rows == 2 and cols == 2,
            "method": "独立性卡方检验（Cramér's V）"}


# ---------------------------------------------------------------- 相关

def pearson_r(x, y, alpha: float = 0.05) -> dict:
    """Pearson 相关系数 + t 检验 + Fisher z 变换 CI。"""
    x = [float(v) for v in x]
    y = [float(v) for v in y]
    n = len(x)
    if n != len(y) or n < 3:
        return {"r": None, "p": None, "method": "需要 n>=3 且等长"}
    mx = sum(x) / n
    my = sum(y) / n
    sxx = sum((v - mx) ** 2 for v in x)
    syy = sum((v - my) ** 2 for v in y)
    sxy = sum((v - mx) * (w - my) for v, w in zip(x, y))
    if sxx <= 0 or syy <= 0:
        return {"r": None, "p": None, "method": "某变量方差为 0"}
    r = sxy / math.sqrt(sxx * syy)
    r = max(-1.0, min(1.0, r))
    t = r * math.sqrt((n - 2) / (1 - r * r)) if abs(r) < 1.0 else math.inf
    p = t_two_sided_p(t, n - 2) if math.isfinite(t) else 0.0
    z = math.atanh(r) if abs(r) < 1.0 else 0.0
    zcrit = normal_ppf(1.0 - alpha / 2.0) / math.sqrt(n - 3)
    return {"r": r, "t": t, "df": n - 2, "p": p, "n": n,
            "ci_lo": math.tanh(z - zcrit), "ci_hi": math.tanh(z + zcrit),
            "alpha": alpha, "method": "Pearson 相关（Fisher z CI）"}


def spearman_r(x, y) -> dict:
    """Spearman 秩相关（并列用平均秩）。"""
    x = [float(v) for v in x]
    y = [float(v) for v in y]
    n = len(x)
    if n != len(y) or n < 3:
        return {"rho": None, "p": None, "method": "需要 n>=3 且等长"}
    rx, _ = _ranks_with_ties(x)
    ry, _ = _ranks_with_ties(y)
    res = pearson_r(rx, ry)
    return {"rho": res["r"], "t": res["t"], "p": res["p"], "n": n,
            "method": "Spearman 秩相关（平均秩并列）"}


# ---------------------------------------------------------------- 效应量

def cohens_d(a, b) -> dict:
    """Cohen's d（合并标准差）、Hedges' g（小样本修正）、95% CI（Hedges-Olkin 近似）。"""
    a = [float(v) for v in a]
    b = [float(v) for v in b]
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return {"d": None, "g": None, "method": "组内 n<2 不可估计"}
    m1 = sum(a) / n1
    m2 = sum(b) / n2
    v1 = sum((x - m1) ** 2 for x in a) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in b) / (n2 - 1)
    sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2))
    if sp <= 0:
        return {"d": None, "g": None, "method": "合并标准差为 0"}
    d = (m1 - m2) / sp
    j = 1.0 - 3.0 / (4.0 * (n1 + n2) - 9.0)
    g = d * j
    se = math.sqrt((n1 + n2) / (n1 * n2) + d * d / (2.0 * (n1 + n2)))
    zcrit = 1.959963984540054
    return {"d": d, "g": g, "ci_lo": d - zcrit * se, "ci_hi": d + zcrit * se,
            "n1": n1, "n2": n2, "pooled_sd": sp, "direction": "group1 - group2",
            "method": "Cohen's d / Hedges' g（合并标准差）"}


def glass_delta(a, control) -> dict:
    """Glass Δ：以对照组标准差标准化（适合方差不齐时）。"""
    a = [float(v) for v in a]
    control = [float(v) for v in control]
    if len(control) < 2:
        return {"delta": None, "method": "对照组 n<2 不可估计"}
    ma = sum(a) / len(a)
    mc = sum(control) / len(control)
    sc = math.sqrt(sum((x - mc) ** 2 for x in control) / (len(control) - 1))
    if sc <= 0:
        return {"delta": None, "method": "对照组标准差为 0"}
    return {"delta": (ma - mc) / sc, "control_sd": sc,
            "method": "Glass Δ（对照组标准差标准化）"}


def diff_ci(a, b, alpha: float = 0.05) -> dict:
    """两独立样本均值差的 Welch 置信区间。"""
    a = [float(v) for v in a]
    b = [float(v) for v in b]
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return {"diff": None, "ci_lo": None, "ci_hi": None, "method": "组内 n<2 不可估计"}
    m1 = sum(a) / n1
    m2 = sum(b) / n2
    v1 = sum((x - m1) ** 2 for x in a) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in b) / (n2 - 1)
    se = math.sqrt(v1 / n1 + v2 / n2)
    df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
    tcrit = t_ppf(1.0 - alpha / 2.0, df)
    diff = m1 - m2
    return {"diff": diff, "ci_lo": diff - tcrit * se, "ci_hi": diff + tcrit * se,
            "alpha": alpha, "df": df, "method": "均值差 Welch CI"}


# ---------------------------------------------------------------- 多重比较校正

def bonferroni(pvalues) -> list:
    """Bonferroni 校正：min(p*n, 1)。"""
    n = len(pvalues)
    return [min(1.0, p * n) for p in pvalues] if n else []


def benjamini_hochberg(pvalues) -> list:
    """Benjamini-Hochberg FDR 校正（返回与输入同序的校正后 p 值）。"""
    n = len(pvalues)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: pvalues[i])
    q = [pvalues[order[i]] * n / (i + 1) for i in range(n)]
    # 从最大 p 开始做 cummin，保证校正值非递减且单调
    for i in range(n - 2, -1, -1):
        q[i] = min(q[i], q[i + 1])
    adj = [0.0] * n
    for i in range(n):
        adj[order[i]] = min(1.0, q[i])
    return adj


# ---------------------------------------------------------------- 自检

def _selftest() -> None:
    """快速数值自检（与已知常数/闭式参考值比对，误差放宽到 1e-6）。

    锚点均为无需外部库即可验证的数学恒等式或公开常数：
    - 正态 CDF/PPF 公开常数；
    - chi2(3.8414588..., 1) == 0.05 是卡方临界值定义；
    - f_p(4, 2, 10) == (5/9)^5 由 I_x(1,5)=1-(1-x)^5 闭式推出；
    - t 与 F 满足 t^2 ~ F(1,ν) 恒等式（内部一致性）。
    """
    assert abs(normal_cdf(1.96) - 0.9750021048517795) < 1e-6
    assert abs(normal_ppf(0.975) - 1.959963984540054) < 1e-6
    assert abs(chi2_p(3.841458820694124, 1.0) - 0.05) < 1e-5
    assert abs(betainc(0.5, 0.5, 0.5) - 0.5) < 1e-9
    assert abs(betainc(1.0, 5.0, 4.0 / 9.0) - (1.0 - (5.0 / 9.0) ** 5)) < 1e-9
    assert abs(f_p(4.0, 2.0, 10.0) - (5.0 / 9.0) ** 5) < 1e-9
    # t 分布与 F 分布的数学恒等式：t^2 ~ F(1, df)
    assert abs(t_two_sided_p(2.0, 10.0) - f_p(4.0, 1.0, 10.0)) < 1e-12
    r = ttest_ind([1, 2, 3, 4, 5], [2, 3, 4, 5, 6], welch=True)
    assert r["p"] is not None and r["df"] > 0
    d = cohens_d([1, 2, 3, 4, 5], [2, 3, 4, 5, 6])
    assert abs(d["d"] + 1.0 / math.sqrt(2.5)) < 1e-9
    assert abs(benjamini_hochberg([0.01, 0.02, 0.03])[0] - 0.03) < 1e-9
    print("statlib selftest OK")


if __name__ == "__main__":
    _selftest()
