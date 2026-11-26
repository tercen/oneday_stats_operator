# oneday stats operator

Tests for subjects measured under several conditions in one acquisition (for example donors × drug conditions,
or patients × timepoints), and against healthy controls:

- **paired Wilcoxon signed-rank** of each condition against a reference condition, paired by subject;
- **paired Student's t** of each condition against the reference (its parametric counterpart);
- **Friedman** across all conditions, paired by subject;
- **repeated-measures ANOVA** across all conditions (sphericity assumed, uncorrected p, η² = SS_condition / SS_total);
- **Mann–Whitney U** of each condition's samples against the healthy controls;
- **Benjamini-Hochberg** within each test, across every cell and comparison of the step.

## Crosstab

The same layout as Tercen's Wilcoxon Test operator, so it can stand in for one:

| zone | what |
|---|---|
| rows × columns | the unit tested: one test per cell (e.g. rows = population; or rows = marker, columns = population) |
| colors | the condition factor, e.g. `s.condition`; optionally also the sample type factor, e.g. `s.sample_type` |
| labels | the subject (pairing unit) factor, e.g. `s.subject` |
| y | the value compared, e.g. the population's proportion of the sample |

With a sample type factor, `sample` rows are the samples, `healthy control` rows the healthy controls, and every
other type (`batch control`, `reference control`) is left out. Without one, every row is a sample.

A subject missing a value for a condition drops out of that pair (missing is "not measured", not zero).
Paired Wilcoxon and each Mann–Whitney group need 3, paired t 2; Friedman and RM-ANOVA need 3 subjects measured in
all of ≥ 3 conditions. Below that the row is kept with a NaN p-value. The paired tests run only when the samples
have more than one condition and some subject is measured under two of them; the healthy comparison only when
healthy controls are present. A design with nothing to compare (one condition and no healthy controls, or different
subjects under different conditions and no healthy controls) is a valid descriptive run: the step finishes with one
`test = none` row per cell, the reason in `comparison`, instead of failing.

## Properties

| name | default | |
|---|---|---|
| `reference_condition` | — | required when some subject is measured under more than one condition |
| `wilcoxon`, `paired_t`, `friedman`, `rm_anova`, `vs_healthy` | true | which tests to run |
| `sample_label`, `healthy_label` | `sample`, `healthy control` | sample type values |
| `alpha` | 0.05 | threshold on the adjusted p-value for `significant` |

## Output

One table joined on (.ri, .ci), one row per cell × test × comparison: `test`, `comparison`, `n`, `n_other`
(healthy controls), `median_diff`, `mean_diff`, `sd_diff`, `eta2`, `statistic` (W, t, χ², F or U), `df1`, `df2`,
`p.value`, `min_p` (the smallest p the exact Wilcoxon or Mann–Whitney can reach at this n: 0.25 for 3 pairs),
`p_adjusted`, `neglog10_p_adjusted`, `significant`. Filter on `test` to plot one of them.

## Provenance and parity

- **Clean-room:** written from the method description of the CYTOSHRINK oneday pipeline's differential
  analysis, using the same scipy calls (`wilcoxon(d, zero_method="wilcox")`, `friedmanchisquare`). None of its
  code is included.
- **Parity:** `tests/parity_local.py` compares the results with that pipeline's functions and saved outputs on
  a local reference run. They were identical on 2026-11-14 (40 paired rows, 20 Friedman rows). The script is
  local only.
- **Pinned versions:** scipy, numpy and pandas are pinned because results depend on the scipy version.
