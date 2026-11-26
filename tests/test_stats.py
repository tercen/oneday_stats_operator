"""CI tests on synthetic data only (no study data in this repo)."""
import numpy as np
import pandas as pd
import pytest
from math import comb

from scipy.stats import f as f_dist
from scipy.stats import friedmanchisquare, mannwhitneyu, ttest_rel, wilcoxon

from oneday_stats.stats import (LONG_COLUMNS, all_tests, bh, friedman, paired_t_vs_reference, paired_vs_reference,
                                rm_anova, vs_healthy)


def long_table(values):
    """values: {(cluster, subject, condition): value}"""
    return pd.DataFrame([{"cluster": k[0], "subject": k[1], "condition": k[2], "value": v}
                         for k, v in values.items()])


def test_bh_matches_definition():
    p = np.array([0.01, 0.04, 0.03, 0.2, np.nan])
    q = bh(p)
    # sorted p 0.01,0.03,0.04,0.2 (m=4): 0.04, 0.0533, 0.0533, 0.2
    assert np.allclose(q[:4], [0.04, 0.04 * 4 / 3, 0.04 * 4 / 3, 0.2])
    assert np.isnan(q[4])


def test_paired_wilcoxon_pairs_by_subject_not_order():
    rng = np.random.default_rng(1)
    vals = {}
    for s in ["s1", "s2", "s3", "s4", "s5"]:
        base = rng.uniform(0.1, 0.3)
        vals[("c1", s, "BL")] = base
        vals[("c1", s, "D1")] = base + rng.uniform(0.01, 0.05)
    long = long_table(vals).sample(frac=1, random_state=3)  # shuffled rows
    out = paired_vs_reference(long, "BL")
    r = out.iloc[0]
    d = np.array([vals[("c1", s, "D1")] - vals[("c1", s, "BL")] for s in ["s1", "s2", "s3", "s4", "s5"]])
    ref = wilcoxon(d, zero_method="wilcox")
    assert r["n_pairs"] == 5 and r["comparison"] == "D1 vs BL"
    assert r["W"] == pytest.approx(ref.statistic) and r["p"] == pytest.approx(ref.pvalue)
    assert r["median_diff"] == pytest.approx(np.median(d))


def test_missing_value_drops_the_subject_and_too_few_pairs_is_nan():
    vals = {("c1", s, c): v for s, c, v in [
        ("s1", "BL", .1), ("s1", "D1", .2), ("s2", "BL", .1), ("s2", "D1", .3), ("s3", "BL", .2)]}
    out = paired_vs_reference(long_table(vals), "BL")
    assert out.iloc[0]["n_pairs"] == 2 and np.isnan(out.iloc[0]["p"])


def test_all_zero_differences_give_p_one():
    # Older scipy raised here (W = NaN, p = 1); the pinned scipy returns W = 0, p = 1. Either way p = 1.
    vals = {("c1", s, c): 0.1 for s in ["s1", "s2", "s3"] for c in ["BL", "D1"]}
    out = paired_vs_reference(long_table(vals), "BL")
    assert out.iloc[0]["p"] == 1.0
    assert out.iloc[0]["W"] == 0.0 or np.isnan(out.iloc[0]["W"])


def test_unknown_reference_is_an_error():
    with pytest.raises(ValueError, match="reference condition"):
        paired_vs_reference(long_table({("c1", "s1", "BL"): .1}), "DMSO")


def test_bh_is_across_clusters_and_comparisons():
    rng = np.random.default_rng(7)
    vals = {(cl, s, c): rng.uniform() for cl in ["c1", "c2"] for s in ["a", "b", "c", "d"]
            for c in ["BL", "X", "Y"]}
    out = paired_vs_reference(long_table(vals), "BL")
    assert len(out) == 4
    assert np.allclose(out["q"], bh(out["p"]))


def test_friedman_matches_scipy_and_drops_incomplete_subjects():
    rng = np.random.default_rng(5)
    vals = {("c1", s, c): rng.uniform() for s in ["a", "b", "c", "d"] for c in ["BL", "C2", "12M"]}
    del vals[("c1", "d", "C2")]
    out = friedman(long_table(vals))
    r = out.iloc[0]
    assert r["n_subjects"] == 3 and r["k_conditions"] == 3
    cols = sorted(["BL", "C2", "12M"])  # pivot orders the conditions
    ref = friedmanchisquare(*[[vals[("c1", s, c)] for s in ["a", "b", "c"]] for c in cols])
    assert r["chi2"] == pytest.approx(ref.statistic) and r["p"] == pytest.approx(ref.pvalue)


def design(seed=11, subjects=("a", "b", "c", "d", "e"), conds=("BL", "C2", "12M"), clusters=("c1", "c2")):
    rng = np.random.default_rng(seed)
    return {(cl, s, c): rng.uniform(0.05, 0.5) for cl in clusters for s in subjects for c in conds}


def test_paired_t_matches_scipy_and_needs_two_pairs():
    vals = design()
    out = paired_t_vs_reference(long_table(vals), "BL")
    r = out[(out["cluster"] == "c2") & (out["comparison"] == "C2 vs BL")].iloc[0]
    x = [vals[("c2", s, "C2")] for s in "abcde"]; y = [vals[("c2", s, "BL")] for s in "abcde"]
    ref = ttest_rel(x, y)
    assert r["t"] == pytest.approx(ref.statistic) and r["p"] == pytest.approx(ref.pvalue) and r["df"] == 4
    assert r["mean_diff"] == pytest.approx(np.mean(np.subtract(x, y)))
    assert r["sd_diff"] == pytest.approx(np.std(np.subtract(x, y), ddof=1))
    two = {k: v for k, v in vals.items() if k[1] in ("a", "b")}
    assert np.isfinite(paired_t_vs_reference(long_table(two), "BL")["p"]).all()      # 2 pairs: tested
    one = {k: v for k, v in vals.items() if k[1] == "a"}
    assert paired_t_vs_reference(long_table(one), "BL")["p"].isna().all()           # 1 pair: not


def two_way_anova_lstsq(m):
    """Independent check: F for condition in value ~ subject + condition by least squares."""
    n, k = m.shape
    y = m.reshape(-1)
    subj = np.repeat(np.arange(n), k); cond = np.tile(np.arange(k), n)
    def design_matrix(with_cond):
        cols = [np.ones(n * k)] + [(subj == i).astype(float) for i in range(1, n)]
        if with_cond:
            cols += [(cond == j).astype(float) for j in range(1, k)]
        return np.column_stack(cols)
    rss = lambda X: float(((y - X @ np.linalg.lstsq(X, y, rcond=None)[0]) ** 2).sum())
    full, reduced = rss(design_matrix(True)), rss(design_matrix(False))
    df1, df2 = k - 1, (n - 1) * (k - 1)
    F = ((reduced - full) / df1) / (full / df2)
    return F, f_dist.sf(F, df1, df2)


def test_rm_anova_matches_least_squares_and_drops_incomplete_subjects():
    vals = design()
    del vals[("c1", "e", "C2")]
    out = rm_anova(long_table(vals)).set_index("cluster")
    conds = sorted(["BL", "C2", "12M"])
    m = np.array([[vals[("c1", s, c)] for c in conds] for s in "abcd"])
    F, p = two_way_anova_lstsq(m)
    r = out.loc["c1"]
    assert r["n_subjects"] == 4 and r["df1"] == 2 and r["df2"] == 6
    assert r["F"] == pytest.approx(F) and r["p"] == pytest.approx(p)
    grand = m.mean()
    assert r["eta2"] == pytest.approx(4 * ((m.mean(axis=0) - grand) ** 2).sum() / ((m - grand) ** 2).sum())
    assert out.loc["c2", "n_subjects"] == 5


def test_rm_anova_needs_three_conditions():
    vals = design(conds=("BL", "C2"))
    assert rm_anova(long_table(vals))["p"].isna().all()


def test_vs_healthy_matches_scipy_and_reports_the_smallest_reachable_p():
    rng = np.random.default_rng(4)
    samples = long_table({("c1", f"p{i}", c): rng.uniform() for i in range(5) for c in ("BL", "M3")})
    healthy = long_table({("c1", f"h{i}", "baseline"): rng.uniform() for i in range(4)})
    out = vs_healthy(samples, healthy).set_index("comparison")
    x = samples[samples["condition"] == "M3"]["value"].to_numpy(); h = healthy["value"].to_numpy()
    ref = mannwhitneyu(x, h, alternative="two-sided")
    r = out.loc["M3 vs healthy"]
    assert r["n"] == 5 and r["n_healthy"] == 4
    assert r["U"] == pytest.approx(ref.statistic) and r["p"] == pytest.approx(ref.pvalue)
    assert r["min_p"] == pytest.approx(2 / comb(9, 5))
    assert r["median_diff"] == pytest.approx(np.median(x) - np.median(h))
    few = vs_healthy(samples, healthy[healthy["subject"].isin(["h0", "h1"])])
    assert few["p"].isna().all()


def test_all_tests_one_schema_and_bh_within_each_test():
    vals = design()
    rng = np.random.default_rng(2)
    healthy = long_table({(cl, f"h{i}", "healthy"): rng.uniform() for cl in ("c1", "c2") for i in range(4)})
    out = all_tests(long_table(vals), "BL", healthy)
    assert list(out.columns) == LONG_COLUMNS
    counts = out.groupby("test").size().to_dict()
    assert counts == {"wilcoxon": 4, "paired_t": 4, "friedman": 2, "rm_anova": 2, "vs_healthy": 6}
    for t, g in out.groupby("test"):
        assert np.allclose(g["q"], bh(g["p"]), equal_nan=True)
    w = out[out["test"] == "wilcoxon"]
    assert np.allclose(w["min_p"], 2 / 2 ** 5)


def test_all_tests_without_conditions_or_healthy():
    one_cond = long_table(design(conds=("baseline",)))
    healthy = long_table({("c1", f"h{i}", "baseline"): 0.1 * i for i in range(4)})
    out = all_tests(one_cond, "", healthy)
    assert set(out["test"]) == {"vs_healthy"}                     # no reference needed with one condition
    none = all_tests(one_cond)                                     # descriptive: one 'none' row per cluster
    assert list(none.columns) == LONG_COLUMNS and set(none["test"]) == {"none"}
    assert sorted(none["cluster"]) == sorted(set(one_cond["cluster"])) and none["p"].isna().all()
    assert none["comparison"].iloc[0] == "nothing to compare: one condition (baseline) and no healthy controls"
    off = all_tests(one_cond, "", healthy, tests=("wilcoxon",))
    assert set(off["test"]) == {"none"} and "switched off" in off["comparison"].iloc[0]
    with pytest.raises(ValueError, match="reference_condition"):
        all_tests(long_table(design()), "")
