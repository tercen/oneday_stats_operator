"""main.py against a stub TercenContext: the crosstab glue, without a Tercen server."""
import runpy
import sys
import types

import numpy as np
import pandas as pd
import pytest

from oneday_stats.stats import all_tests


class StubCtx:
    def __init__(self, qt, props, colors=("s.condition",), labels=("s.subject",)):
        self.qt, self.props = qt, props
        self.colors, self.labels = list(colors), list(labels)
        self.saved = None

    def operator_property(self, name, typeFn=str, default=None):
        return self.props.get(name, default)

    def select(self, names, df_lib="pandas"):
        return self.qt[names].copy()

    def add_namespace(self, df):
        return df.rename(columns={c: f"ds9.{c}" for c in df.columns if not c.startswith(".")})

    def save(self, tables):
        self.saved = tables


def run(stub, monkeypatch):
    fake = types.ModuleType("tercen.client.context")
    fake.TercenContext = lambda: stub
    monkeypatch.setitem(sys.modules, "tercen", types.ModuleType("tercen"))
    monkeypatch.setitem(sys.modules, "tercen.client", types.ModuleType("tercen.client"))
    monkeypatch.setitem(sys.modules, "tercen.client.context", fake)
    sys.modules["tercen.client"].context = fake
    runpy.run_path("main.py", run_name="__main__")
    return stub.saved


def crosstab(seed=3, n_ri=3, n_ci=2, healthy=0, batch=0):
    rng = np.random.default_rng(seed)
    rows = []
    for ri in range(n_ri):
        for ci in range(n_ci):
            for s in ["p1", "p2", "p3", "p4"]:
                for c in ["BL", "C2", "12M"]:
                    rows.append({".ri": ri, ".ci": ci, ".y": rng.uniform(), "s.condition": c, "s.subject": s,
                                 "s.sample_type": "sample"})
            for i in range(healthy):
                rows.append({".ri": ri, ".ci": ci, ".y": rng.uniform(), "s.condition": "healthy",
                             "s.subject": f"h{i}", "s.sample_type": "healthy control"})
            for i in range(batch):
                rows.append({".ri": ri, ".ci": ci, ".y": 100.0, "s.condition": "BL", "s.subject": "Leuk-016",
                             "s.sample_type": "batch control"})
    return pd.DataFrame(rows)


def long_of(qt):
    return qt.rename(columns={".y": "value", "s.condition": "condition", "s.subject": "subject"}).assign(
        cluster=lambda d: d[".ri"].astype(np.int64) * 1_000_000_000 + d[".ci"])


def test_one_table_one_row_per_cell_test_and_comparison(monkeypatch):
    qt = crosstab()
    out = run(StubCtx(qt, {"reference_condition": "BL"}), monkeypatch)
    assert isinstance(out, pd.DataFrame)
    assert out.groupby("ds9.test").size().to_dict() == {"wilcoxon": 12, "paired_t": 12, "friedman": 6, "rm_anova": 6}
    assert out[".ri"].dtype == np.int32 and out[".ci"].dtype == np.int32
    assert {"ds9.p.value", "ds9.p_adjusted", "ds9.neglog10_p_adjusted", "ds9.significant", "ds9.statistic",
            "ds9.min_p", "ds9.comparison", "ds9.n"} <= set(out.columns)
    ref = all_tests(long_of(qt)[["cluster", "subject", "condition", "value"]], "BL")
    got = out[out["ds9.test"] == "wilcoxon"].sort_values([".ri", ".ci", "ds9.comparison"])
    exp = ref[ref["test"] == "wilcoxon"].sort_values(["cluster", "comparison"])
    assert np.allclose(got["ds9.statistic"], exp["statistic"]) and np.allclose(got["ds9.p_adjusted"], exp["q"])


def test_sample_type_on_colors_adds_vs_healthy_and_drops_batch_controls(monkeypatch):
    qt = crosstab(healthy=4, batch=1)
    for colors in [("s.condition", "s.sample_type"), ("s.sample_type", "s.condition")]:
        out = run(StubCtx(qt, {"reference_condition": "BL"}, colors=colors), monkeypatch)
        monkeypatch.undo()
        assert out.groupby("ds9.test").size()["vs_healthy"] == 6 * 3
        assert (out["ds9.n"][out["ds9.test"] == "wilcoxon"] == 4).all()      # the batch control is not a pair
        vh = out[out["ds9.test"] == "vs_healthy"]
        assert (vh["ds9.n_other"] == 4).all() and (vh["ds9.n"] == 4).all()


def test_switching_tests_off(monkeypatch):
    out = run(StubCtx(crosstab(), {"reference_condition": "BL", "paired_t": "false", "rm_anova": "false"}), monkeypatch)
    assert set(out["ds9.test"]) == {"wilcoxon", "friedman"}


def test_reference_is_required_with_several_conditions(monkeypatch):
    with pytest.raises(ValueError, match="reference_condition"):
        run(StubCtx(crosstab(), {}), monkeypatch)


def test_omnibus_only_needs_no_reference(monkeypatch):
    out = run(StubCtx(crosstab(), {"wilcoxon": "false", "paired_t": "false"}), monkeypatch)
    assert set(out["ds9.test"]) == {"friedman", "rm_anova"}


def test_one_condition_against_healthy_needs_no_reference(monkeypatch):
    qt = crosstab(healthy=4)
    qt = qt[(qt["s.condition"] == "BL") | (qt["s.sample_type"] == "healthy control")]
    out = run(StubCtx(qt, {}, colors=("s.condition", "s.sample_type")), monkeypatch)
    assert set(out["ds9.test"]) == {"vs_healthy"}


def test_one_condition_without_healthy_controls_says_nothing_to_compare(monkeypatch):
    """Studio 2026-11-26: a Lyme day without its sample sheet (4 samples, all BL, no healthy controls) failed both
    test steps; a descriptive design now finishes with one 'none' row per cell that says why."""
    qt = crosstab(batch=1)
    qt = qt[qt["s.condition"] == "BL"]
    out = run(StubCtx(qt, {}, colors=("s.condition", "s.sample_type")), monkeypatch)
    assert len(out) == 6 and set(out["ds9.test"]) == {"none"}                  # one row per (row, column) cell
    assert set(out["ds9.comparison"]) == {"nothing to compare: one condition (BL) and no healthy controls"}
    assert (out["ds9.n"] == 4).all() and out["ds9.p.value"].isna().all() and (out["ds9.significant"] == 0).all()


def test_conditions_without_pairs_need_no_reference(monkeypatch):
    """Different subjects under different conditions: nothing to pair, so no reference is asked for; with healthy
    controls each condition is compared with them."""
    qt = crosstab(healthy=4)
    smp = qt["s.sample_type"] == "sample"
    qt = qt[~smp | ((qt["s.condition"] == "BL") & qt["s.subject"].isin(["p1", "p2"]))
            | ((qt["s.condition"] == "C2") & qt["s.subject"].isin(["p3", "p4"]))]
    out = run(StubCtx(qt[qt["s.sample_type"] == "sample"], {}), monkeypatch)
    monkeypatch.undo()
    assert set(out["ds9.test"]) == {"none"}
    assert out["ds9.comparison"].iloc[0].startswith("nothing to compare: no subject is measured under two conditions")
    out = run(StubCtx(qt, {}, colors=("s.condition", "s.sample_type")), monkeypatch)
    assert set(out["ds9.test"]) == {"vs_healthy"} and set(out["ds9.comparison"]) == {"BL vs healthy", "C2 vs healthy"}


def test_no_cells_saves_an_empty_table_with_the_usual_columns(monkeypatch):
    # a panel with no state markers: the state tests get no cells and must not fail the workflow
    full = run(StubCtx(crosstab(), {"reference_condition": "BL"}), monkeypatch)
    monkeypatch.undo()
    out = run(StubCtx(crosstab().iloc[0:0], {}, colors=("s.condition", "s.sample_type")), monkeypatch)
    assert isinstance(out, pd.DataFrame) and len(out) == 0
    assert list(out.columns) == [c for c in full.columns if c not in ("ds9.test", "ds9.comparison")], \
        "the client cannot encode an empty text column: numeric columns only"
    assert out[".ri"].dtype == np.int32 and all(out[c].dtype == float for c in out.columns if c.startswith("ds9."))


def test_rows_but_no_sample_or_healthy_rows_is_still_an_error(monkeypatch):
    qt = crosstab(batch=2)
    with pytest.raises(ValueError, match="sample type"):
        run(StubCtx(qt[qt["s.sample_type"] == "batch control"], {}, colors=("s.condition", "s.sample_type")),
            monkeypatch)


def test_needs_one_label_and_a_recognisable_type_factor(monkeypatch):
    with pytest.raises(ValueError, match="labels"):
        run(StubCtx(crosstab(), {"reference_condition": "BL"}, labels=()), monkeypatch)
    monkeypatch.undo()
    with pytest.raises(ValueError, match="sample type"):
        run(StubCtx(crosstab(), {"reference_condition": "BL"}, colors=("s.condition", "s.subject")), monkeypatch)


def test_table_serialises_with_the_real_client(monkeypatch):
    """Regression: pandas 3 string columns broke TSON encoding on Studio (TsonError: Unknown object type)."""
    tsu = pytest.importorskip("tercen.util.helper_functions")
    from tercen.http.HttpClientService import encodeTSON
    from tercen.model.impl import OperatorResult
    out = run(StubCtx(crosstab(healthy=3), {"reference_condition": "BL"}, colors=("s.condition", "s.sample_type")),
              monkeypatch)
    monkeypatch.undo()
    r = OperatorResult()
    r.tables = [tsu.dataframe_to_table(out)[0]]
    assert len(encodeTSON(r.toJson())) > 0
