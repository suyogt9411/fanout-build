# Worked non-code splits

All of these ran through the same loop; only `--kind`, `--deliverable`/`--writes` and the verify command differ.

- **Docs set / handbook**: W0 = skeleton + glossary (main chat), W1 = one worker per
  chapter via `--deliverable`, W2 = integrator merges index and cross-links.
- **Audit a config or a spec**: W0 = one `answer` worker per claim group, digest is the
  verdict table — this is the shape used in the live proof below.
- **Dataset / migration**: W0 = schema probe, W1 = one worker per partition or table
  with `--owns out/part-*.parquet`, `--verify` per unit plus a global row-count assert.
- **Research sweep**: W0 = source triage, W1 = one worker per candidate to read, each
  returning `verdict | confidence | number | sources`. The main chat never sees the
  sources themselves.
- **Test suite backfill**: W1 = one worker per module, `--owns tests/test_<mod>.py`,
  `--verify "pytest -q tests/test_<mod>.py"`.

