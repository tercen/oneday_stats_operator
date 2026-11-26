"""Tests for single-acquisition (oneday) designs: subjects measured under several conditions, and healthy controls.

Written from the method description of the CYTOSHRINK oneday pipeline's differential analysis, not from its code:
  - paired Wilcoxon signed-rank of each condition against a reference condition, paired by subject;
  - paired Student's t of each condition against the reference (its parametric counterpart);
  - Friedman omnibus across all conditions, paired by subject;
  - repeated-measures ANOVA across all conditions (one-way, subject + condition; sphericity assumed, uncorrected p);
  - Benjamini-Hochberg across each test's rows.
Added for designs with healthy controls (not in that pipeline): each condition's samples against the healthy
controls, Mann-Whitney U, two-sided.
The scipy calls and their options are the ones that pipeline documents, so results agree with it on the same
frequencies (checked locally by tests/parity_local.py; never in CI, never vendored).

Input is long: one value per (cluster, subject, condition). A missing value (no row) is "not measured", not zero:
that subject drops out of the pairs for that cluster, as in the reference pipeline. Repeated rows for one
(cluster, subject, condition) are averaged.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from math import comb

from scipy.stats import f as f_dist
from scipy.stats import friedmanchisquare, mannwhitneyu, ttest_rel, wilcoxon

MIN_PAIRS = 3        # Wilcoxon, and each group of Mann-Whitney
MIN_PAIRS_T = 2      # paired t needs one degree of freedom


def bh(p) -> np.ndarray:
    """Benjamini-Hochberg q-values; non-finite p stay NaN and are left out of the ranking."""
    p = np.asarray(p, dtype=float)
    q = np.full(p.shape, np.nan)
    ok = np.isfinite(p)
    m = int(ok.sum())
    if m == 0:
        return q
    pv = p[ok]
    order = np.argsort(pv)
    scaled = pv[order] * m / np.arange(1, m + 1)
    scaled = np.minimum.accumulate(scaled[::-1])[::-1]
    out = np.empty(m)
    out[order] = np.clip(scaled, 0.0, 1.0)
    q[ok] = out
    return q


def _matrix(long: pd.DataFrame, cluster) -> pd.DataFrame:
    """subject x condition values for one cluster (mean over repeats)."""
    sub = long[long["cluster"] == cluster]
    return sub.pivot_table(index="subject", columns="condition", values="value", aggfunc="mean")


def paired_vs_reference(long: pd.DataFrame, reference: str, alpha: float = 0.05) -> pd.DataFrame:
    """One row per cluster x (condition vs reference): n_pairs, median_diff, W, p, q, sig."""
    conds = sorted(set(long["condition"]) - {reference})
    if reference not in set(long["condition"]):
        raise ValueError(f"reference condition {reference!r} not in the data; conditions: "
                         f"{sorted(set(long['condition']))}")
    rows = []
    for cl in sorted(long["cluster"].unique(), key=str):
        m = _matrix(long, cl)
        for c in conds:
            row = {"cluster": cl, "comparison": f"{c} vs {reference}", "n_pairs": 0,
                   "median_diff": np.nan, "W": np.nan, "p": np.nan}
            if reference in m.columns and c in m.columns:
                pair = m[[reference, c]].dropna()
                row["n_pairs"] = len(pair)
                if len(pair) >= MIN_PAIRS:
                    d = pair[c] - pair[reference]
                    row["median_diff"] = float(d.median())
                    try:
                        res = wilcoxon(d.to_numpy(), zero_method="wilcox")
                        row["W"], row["p"] = float(res.statistic), float(res.pvalue)
                    except ValueError:  # every difference is zero
                        row["W"], row["p"] = np.nan, 1.0
            rows.append(row)
    out = pd.DataFrame(rows, columns=["cluster", "comparison", "n_pairs", "median_diff", "W", "p"])
    out["q"] = bh(out["p"])
    out["sig"] = out["q"] < alpha
    return out


def friedman(long: pd.DataFrame, alpha: float = 0.05) -> pd.DataFrame:
    """One row per cluster: n_subjects, k_conditions, chi2, p, q, sig (subjects with any gap are dropped)."""
    rows = []
    for cl in sorted(long["cluster"].unique(), key=str):
        m = _matrix(long, cl).dropna(axis=0)
        row = {"cluster": cl, "n_subjects": m.shape[0], "k_conditions": m.shape[1], "chi2": np.nan, "p": np.nan}
        if m.shape[0] >= 3 and m.shape[1] >= 3:
            try:
                res = friedmanchisquare(*[m[c].to_numpy() for c in m.columns])
                row["chi2"], row["p"] = float(res.statistic), float(res.pvalue)
            except Exception:  # degenerate input: leave NaN, as the reference does
                pass
        rows.append(row)
    out = pd.DataFrame(rows, columns=["cluster", "n_subjects", "k_conditions", "chi2", "p"])
    out["q"] = bh(out["p"])
    out["sig"] = out["q"] < alpha
    return out


def paired_t_vs_reference(long: pd.DataFrame, reference: str, alpha: float = 0.05) -> pd.DataFrame:
    """One row per cluster x (condition vs reference): n_pairs, mean_diff, sd_diff, t, df, p, q, sig."""
    if reference not in set(long["condition"]):
        raise ValueError(f"reference condition {reference!r} not in the data; conditions: "
                         f"{sorted(set(long['condition']))}")
    conds = sorted(set(long["condition"]) - {reference})
    rows = []
    for cl in sorted(long["cluster"].unique(), key=str):
        m = _matrix(long, cl)
        for c in conds:
            row = {"cluster": cl, "comparison": f"{c} vs {reference}", "n_pairs": 0, "mean_diff": np.nan,
                   "sd_diff": np.nan, "t": np.nan, "df": np.nan, "p": np.nan}
            if reference in m.columns and c in m.columns:
                pair = m[[reference, c]].dropna()
                n = len(pair)
                row["n_pairs"], row["df"] = n, n - 1
                if n >= MIN_PAIRS_T:
                    d = pair[c] - pair[reference]
                    row["mean_diff"], row["sd_diff"] = float(d.mean()), float(d.std(ddof=1))
                    try:
                        res = ttest_rel(pair[c], pair[reference])
                        row["t"], row["p"] = float(res.statistic), float(res.pvalue)
                    except Exception:
                        pass
            rows.append(row)
    out = pd.DataFrame(rows, columns=["cluster", "comparison", "n_pairs", "mean_diff", "sd_diff", "t", "df", "p"])
    out["q"] = bh(out["p"])
    out["sig"] = out["q"] < alpha
    return out


def rm_anova(long: pd.DataFrame, alpha: float = 0.05) -> pd.DataFrame:
    """One row per cluster: n_subjects, k_conditions, F, df1, df2, p, eta2, q, sig.

    One-way repeated measures: SS_total = SS_subject + SS_condition + SS_error over the subjects measured in
    every condition; F = MS_condition / MS_error on (k-1, (n-1)(k-1)) df, uncorrected p; eta2 = SS_condition /
    SS_total. Needs n >= 3 subjects and k >= 3 conditions."""
    rows = []
    for cl in sorted(long["cluster"].unique(), key=str):
        m = _matrix(long, cl).dropna(axis=0)
        n, k = m.shape
        row = {"cluster": cl, "n_subjects": n, "k_conditions": k, "F": np.nan, "df1": k - 1,
               "df2": (n - 1) * (k - 1), "p": np.nan, "eta2": np.nan}
        if n >= 3 and k >= 3:
            v = m.to_numpy(float)
            grand = v.mean()
            ss_total = ((v - grand) ** 2).sum()
            ss_subj = k * ((v.mean(axis=1) - grand) ** 2).sum()
            ss_cond = n * ((v.mean(axis=0) - grand) ** 2).sum()
            ss_err = ss_total - ss_subj - ss_cond
            df1, df2 = k - 1, (n - 1) * (k - 1)
            if ss_err > 0:
                F = (ss_cond / df1) / (ss_err / df2)
                row["F"], row["p"] = float(F), float(f_dist.sf(F, df1, df2))
            if ss_total > 0:
                row["eta2"] = float(ss_cond / ss_total)
        rows.append(row)
    out = pd.DataFrame(rows, columns=["cluster", "n_subjects", "k_conditions", "F", "df1", "df2", "p", "eta2"])
    out["q"] = bh(out["p"])
    out["sig"] = out["q"] < alpha
    return out


def vs_healthy(samples: pd.DataFrame, healthy: pd.DataFrame, alpha: float = 0.05) -> pd.DataFrame:
    """One row per cluster x condition: the condition's samples against the healthy controls (all conditions of
    the healthy controls pooled), Mann-Whitney U two-sided, scipy's default method. One value per subject (mean
    of repeats). Fewer than 3 in either group gives NaN. Columns: n, n_healthy, median_diff (samples - healthy),
    U, p, min_p (the smallest p the exact test can reach for these group sizes), q, sig."""
    rows = []
    conds = sorted(set(samples["condition"]))
    for cl in sorted(set(samples["cluster"]) | set(healthy["cluster"]), key=str):
        h = healthy[healthy["cluster"] == cl].groupby("subject")["value"].mean().dropna()
        for c in conds:
            x = samples[(samples["cluster"] == cl) & (samples["condition"] == c)].groupby("subject")["value"].mean().dropna()
            row = {"cluster": cl, "comparison": f"{c} vs healthy", "n": len(x), "n_healthy": len(h),
                   "median_diff": np.nan, "U": np.nan, "p": np.nan, "min_p": np.nan}
            if len(x) >= MIN_PAIRS and len(h) >= MIN_PAIRS:
                row["median_diff"] = float(x.median() - h.median())
                res = mannwhitneyu(x.to_numpy(), h.to_numpy(), alternative="two-sided")
                row["U"], row["p"] = float(res.statistic), float(res.pvalue)
                row["min_p"] = min(1.0, 2.0 / comb(len(x) + len(h), len(x)))
            rows.append(row)
    out = pd.DataFrame(rows, columns=["cluster", "comparison", "n", "n_healthy", "median_diff", "U", "p", "min_p"])
    out["q"] = bh(out["p"])
    out["sig"] = out["q"] < alpha
    return out


TESTS = ("wilcoxon", "paired_t", "friedman", "rm_anova", "vs_healthy")
NONE_TEST = "none"
LONG_COLUMNS = ["cluster", "test", "comparison", "n", "n_other", "median_diff", "mean_diff", "sd_diff", "eta2",
                "statistic", "df1", "df2", "p", "min_p", "q", "sig"]


def has_pairs(long: pd.DataFrame) -> bool:
    """True when at least one subject is measured under two or more conditions: only then is there anything
    for the paired tests to pair."""
    return bool((long.groupby("subject")["condition"].nunique() > 1).any()) if len(long) else False


def nothing_to_compare(long: pd.DataFrame, healthy: pd.DataFrame | None, why: str) -> pd.DataFrame:
    """One `none` row per cell, saying why nothing was compared: a design without a comparison (one condition,
    no healthy controls) is a valid descriptive run, so the step finishes with a table that says so, the way a
    test below its minimum n keeps its row with a NaN p, rather than failing the workflow."""
    cells = set(long["cluster"]) | (set(healthy["cluster"]) if healthy is not None else set())
    n = long.groupby("cluster")["subject"].nunique()
    out = pd.DataFrame([{"cluster": cl, "test": NONE_TEST, "comparison": why, "n": float(n.get(cl, 0))}
                        for cl in sorted(cells, key=str)]).reindex(columns=LONG_COLUMNS)
    out["sig"] = False
    return out


def all_tests(long: pd.DataFrame, reference: str = "", healthy: pd.DataFrame | None = None,
              tests=TESTS, alpha: float = 0.05) -> pd.DataFrame:
    """Every requested test as one long table (LONG_COLUMNS), so the output has the same columns whatever the
    design. `long` holds the samples (cluster, subject, condition, value); `healthy` the healthy controls.
    The paired tests run only when the samples have more than one condition and some subject is measured under
    two of them (then `reference` is required); vs_healthy only when healthy controls are given. When nothing
    applies, one `none` row per cell says why (see nothing_to_compare). BH is applied within each test, across
    all its rows."""
    parts = []
    conds = set(long["condition"])
    paired = len(conds) > 1 and has_pairs(long)
    with_healthy = healthy is not None and len(healthy) > 0
    if paired and not reference and ({"wilcoxon", "paired_t"} & set(tests)):
        raise ValueError(f"Set reference_condition to one of {sorted(conds)}")
    if paired and "wilcoxon" in tests:
        r = paired_vs_reference(long, reference, alpha)
        n = r["n_pairs"].astype(float)
        parts.append(r.rename(columns={"n_pairs": "n", "W": "statistic"})
                     .assign(test="wilcoxon", min_p=np.where(n >= MIN_PAIRS, np.minimum(1.0, 2.0 / 2.0 ** n), np.nan)))
    if paired and "paired_t" in tests:
        r = paired_t_vs_reference(long, reference, alpha)
        parts.append(r.rename(columns={"n_pairs": "n", "t": "statistic", "df": "df1"}).assign(test="paired_t"))
    if paired and "friedman" in tests:
        r = friedman(long, alpha)
        parts.append(r.rename(columns={"n_subjects": "n", "k_conditions": "df1", "chi2": "statistic"})
                     .assign(test="friedman", comparison="across conditions", df1=lambda d: d["df1"] - 1))
    if paired and "rm_anova" in tests:
        r = rm_anova(long, alpha)
        parts.append(r.drop(columns=["k_conditions"]).rename(columns={"n_subjects": "n", "F": "statistic"})
                     .assign(test="rm_anova", comparison="across conditions"))
    if with_healthy and "vs_healthy" in tests:
        r = vs_healthy(long, healthy, alpha)
        parts.append(r.rename(columns={"n_healthy": "n_other", "U": "statistic"}).assign(test="vs_healthy"))
    parts = [p for p in parts if len(p)]
    if not parts:
        if not conds:
            why = "no samples"
        elif paired or with_healthy:
            why = "the tests that fit this design are switched off"
        elif len(conds) > 1:
            why = "no subject is measured under two conditions and there are no healthy controls"
        else:
            why = f"one condition ({next(iter(conds))}) and no healthy controls"
        return nothing_to_compare(long, healthy, f"nothing to compare: {why}")
    out = pd.concat([p.reindex(columns=LONG_COLUMNS) for p in parts], ignore_index=True)
    out["sig"] = out["sig"].astype(bool)
    return out
