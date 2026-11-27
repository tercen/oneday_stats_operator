"""oneday stats: tests for subjects measured under several conditions in one acquisition, and healthy controls.

Crosstab (the convention of Tercen's Wilcoxon Test operator, so it can replace one in place)
  rows x columns  the unit tested: one test per (row, column) cell, e.g. rows = population, or
                  rows = marker and columns = population
  colors          the condition factor (e.g. s.condition); optionally also the sample type factor
                  (e.g. s.sample_type), recognised as the one holding `sample_label` / `healthy_label` values
  labels          the subject factor, the pairing unit (e.g. s.subject)
  y               the value compared, e.g. a population's proportion of the sample
With a sample type factor, rows of type `sample_label` are the samples, rows of type `healthy_label` the healthy
controls, and every other type (batch control, reference control) is left out.

One table comes back, joined on (.ri, .ci), one row per cell x test x comparison (a design with nothing to compare,
such as one condition and no healthy controls, gives one test = "none" row per cell, the reason in comparison):
  test (wilcoxon | paired_t | friedman | rm_anova | vs_healthy), comparison, n, n_other, median_diff,
  mean_diff, sd_diff, eta2, statistic, df1, df2, p.value, min_p, p_adjusted, neglog10_p_adjusted, significant
Each test is Benjamini-Hochberg adjusted across all its rows (every cell and comparison of the step).
"""
import numpy as np
import pandas as pd
from tercen.client import context as ctx

from oneday_stats.stats import LONG_COLUMNS, NONE_TEST, TESTS, all_tests

EMPTY_INPUT = "nothing to test: no cells in the input (e.g. no state markers in the panel)"

tc = ctx.TercenContext()


def prop(name, default):
    try:
        v = tc.operator_property(name, typeFn=str, default=str(default))
    except Exception:
        v = default
    return default if v is None or v == "" else v


def flag(name):
    return str(prop(name, "true")).lower() in ("true", "1", "yes")


if len(tc.labels) != 1 or len(tc.colors) not in (1, 2):
    raise ValueError("Put the condition factor on colors (optionally with the sample type factor) and the "
                     "subject (pairing) factor on labels.")
subject_f = tc.labels[0]
reference = prop("reference_condition", "")
alpha = float(prop("alpha", 0.05))
sample_label = prop("sample_label", "sample")
healthy_label = prop("healthy_label", "healthy control")
tests = [t for t in TESTS if flag(t)]

def tests_of(df):
    """The tests of a non-empty crosstab (the original glue)."""
    type_f = None
    if len(tc.colors) == 2:
        held = {f: set(df[f].astype(str)) for f in tc.colors}
        typed = [f for f in tc.colors if held[f] & {sample_label, healthy_label}]
        if len(typed) != 1:
            raise ValueError(f"With two color factors, exactly one must be the sample type, holding "
                             f"{sample_label!r} and/or {healthy_label!r}; found {held}")
        type_f = typed[0]
    condition_f = [f for f in tc.colors if f != type_f][0]

    df = df.rename(columns={".y": "value", condition_f: "condition", subject_f: "subject"})
    df["condition"] = df["condition"].astype(str)
    df["subject"] = df["subject"].astype(str)
    df["cluster"] = df[".ri"].astype(np.int64) * 1_000_000_000 + df[".ci"].astype(np.int64)  # one unit per cell
    cols = ["cluster", "subject", "condition", "value"]
    if type_f is None:
        samples, healthy = df[cols], None
    else:
        kind = df[type_f].astype(str)
        samples, healthy = df.loc[kind == sample_label, cols], df.loc[kind == healthy_label, cols]

    res = all_tests(samples, reference, healthy, tests, alpha)
    if res.empty:
        raise ValueError(f"No data to test: no {sample_label!r} or {healthy_label!r} rows in the input.")
    return res


df = tc.select([".ri", ".ci", ".y", *tc.colors, subject_f], df_lib="pandas")
if df.empty:
    # No cells at all, e.g. a panel with no state markers leaves the state tests nothing to test: the step
    # finishes with an empty table of the usual columns instead of failing the workflow.
    # The Python client cannot send a zero-row table (it types each column from its first value), so the result
    # is one 'none' row on cell 0 saying why, like a design with nothing to compare.
    print("oneday stats: the input is empty (no cells): nothing to test, saving one 'none' row")
    res = pd.DataFrame([{"cluster": 0, "test": NONE_TEST, "comparison": EMPTY_INPUT, "n": 0.0}]).reindex(columns=LONG_COLUMNS)
    res["cluster"] = res["cluster"].astype(np.int64)
    res["sig"] = False
else:
    res = tests_of(df)
if len(res) and (res["test"] == NONE_TEST).all():
    print(f"oneday stats: {res['comparison'].iloc[0]}; one '{NONE_TEST}' row per cell")
out = res.rename(columns={"p": "p.value", "q": "p_adjusted", "sig": "significant"})
cell = out.pop("cluster").astype(np.int64)
out.insert(0, ".ri", (cell // 1_000_000_000).astype(np.int32))
out.insert(1, ".ci", (cell % 1_000_000_000).astype(np.int32))
out["neglog10_p_adjusted"] = -np.log10(out["p_adjusted"].astype(float).clip(lower=1e-300))
out["significant"] = out["significant"].astype(float)
for c in out.columns:
    if c in ("test", "comparison"):
        # pandas 3 stores strings as a StringArray, which the client's TSON encoder rejects ("Unknown object type")
        out[c] = out[c].astype(str).astype(object)
    elif c not in (".ri", ".ci"):
        out[c] = out[c].astype(float)
tc.save(tc.add_namespace(out))
