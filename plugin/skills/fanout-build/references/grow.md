# Growing a run mid-flight

The plan is a guess. Big tasks come back bigger than they were scoped, and the loop has to absorb
that without a re-init: `run.json` is append-only in practice, waves are recomputed from `deps` on
every call, so a unit added at 3 a.m. folds in the same digest as the ones dispatched at midnight.

## Commands

```bash
fan.py task --id T07 --title "late unit" --owns src/g.py --verify "pytest -q src/g.py"   # add
fan.py plan                                                                              # re-wave
fan.py next                                                                              # who can go now
fan.py scale --max-parallel 6 --why "audit found 3 more surfaces"                        # budget
fan.py fold --wave 1 --done-only                                                         # fold the growth
```

`scale` writes `st["maxParallel"]`, logs `scale maxParallel 3->6 <why>`, and prints the arithmetic it
used:

```
MAX_PARALLEL=6 (was 3) inflight=2 slots=4 ready=3 dispatchable_now=3
each extra worker is a full conversation on the user's quota; wave count does not change
still held back: <n> task(s) - scale again or let a slot free with fold/done
```

It refuses `--max-parallel 0` (`die`, exit 1) and never touches task state — the budget and the
work are separate concerns, which is what makes it safe to raise and lower repeatedly. `next` names
the remedy on the overflow line (`queued T07 (over maxParallel=1) -> fan.py scale --max-parallel 2`),
so a held-back run tells you how to unstick it instead of just printing a shorter list.

## Triggers — widen when any of these fire

| Signal | Evidence in the run | Move |
| --- | --- | --- |
| `queued … (over maxParallel=N)` | `fan.py next` after a `plan` | `scale` to `inflight + ready`, or close/fold to free slots. Never leave a ready task un-dispatched across a fold. |
| Worker says its unit is bigger than scoped | `NOTES:`/`FOLLOWUP:` line in its handoff | Split it: one new task per half with `--deps` empty, then `fan.py mark --task <old> --status partial --reason "split into …"`. The worker's file ownership moves with the new tasks. |
| Spec exceeds 20 KB, or `--owns` lists more than ~4 files | `plan` output, or the size of `specs/T0x.md` | Split before dispatch. A worker that reads too much writes too little, and the handoff degenerates into narration. |
| Verify times out on one task repeatedly | `verify=timeout` in the fold line | Narrow the unit; do not raise `--timeout`. A gate that needs minutes is a gate covering two units. |
| A wave returns more `FOLLOWUP:` lines than tasks | `INTEGRATION FOLLOWUPS:` block in `FOLD.md` | The decomposition was wrong, not the workers. Make the followups the next wave's tasks, each with its own `--owns`. |
| A worker stalls or is blocked | `fan.py fail --task T --reason …` | Re-dispatch as two narrower tasks with the failure reason pasted into the new spec — the reason is the cheapest context you can give a child. |
| The tree moved under the run | `DRIFT` from `fold` | Not a size problem: fix or re-dispatch, then `--allow-drift`. See the stale-green rows in SKILL.md. |

## Cost model

Every worker is a full conversation on the user's quota, with its own cold start, its own
skill loads, and its own copy of the brief. Two workers on half-units cost more than one worker on
the whole unit — you buy them for the context isolation and the disjoint ownership, not throughput.
Scale to the number of units that are actually ready, not to a number that looks ambitious.

A 4-worker wave of this shape produced a 10 120 B fold digest carrying 73 tests, a 15-check
diagnostics CLI, a 530-line architecture doc plus its drift gate, and a 13-finding audit; the main
chat paid ~10 KB once. The same work in one session costs the transcript of four reads of the same
tree.

## Boundaries

- A task created after its wave was folded still needs a `fold --wave N` pass; `fold` walks every
  wave unless `--wave` is given, so late units appear in the next digest automatically.
- Late units inherit `--kind` from the run unless overridden per task.
- Ownership collisions are checked at `task`/`plan` time against the whole run, including tasks that
  already closed — a late unit cannot quietly re-own a finished worker's file.
- Never raise parallelism by editing `run.json` by hand; `scale` is the only writer of the field and
  it logs the change.
