# Weekly rank promotion to T3 (draft)

Status: proposed on 2026-12-11. Opt-in: nothing runs until someone calls
`tools/run_t3_weekly.py`, and the ledger changes only with `--apply`.

A follow-up proposal makes T3 a proposable-candidate tier gated only by kill checks, with this weekly ranking ordering the T3 queue: [T3_PROPOSABLE_CANDIDATE_PROPOSAL.md](T3_PROPOSABLE_CANDIDATE_PROPOSAL.md).

## Why

The strict triage gate promotes a held T2 target only when all nine gates in
`triage_gates.GATES` pass. The 2026-12 replays held 137 of 138 targets at T2
and promoted none ([T2 triage v3](T2_TRIAGE_V3.md)). Every held entry missed
the event-time review and the guarded repeat, and most missed crowding and
localization. The T3 tools (PRF source fits, RV and archive-spectra probes)
are the measurements that could lift several of those gates, so the queue
never reaches the tools that could clear it.

## Rule

Once per ISO week, `cygnus.t3_weekly.weekly_promotion` reads the latest
`TRIAGE.json` result for each target and does the following.

1. **Eligibility.** The target is held at T2 and its ranking S/N is at least
   the discovery floor (`BUCKET_MIN_SNR` = 4). The ranking S/N is the larger
   of the best positive-depth event's S/N and, for a near miss, the stacked
   S/N. Closed targets stay closed and are not ranked.
2. **Rank.** Passed strict gates (descending), then failed notes
   (ascending), then ranking S/N (descending), then name.
3. **Promote.** The top `quota` (default 3) targets not promoted in an
   earlier week move to T3 with disposition `promoted_t3_weekly`. A week runs
   once: a second receipt for the same week is refused.

### Failed checks are notes

Unmet strict gates, failed or inconclusive discovery checks, failed or
inconclusive localization and triage re-measurement conflicts are written to
the promoted target's `notes`, each with its state and source. They lower
the rank and do not block promotion.

### Multi-epoch stacking for near misses

A near miss has at most two unmet strict gates or a best event below S/N 4.
`stack_events` combines every open positive-depth event at a distinct epoch
by inverse-variance weighting. It takes all open events, so it never picks a
favourable subset. It refuses the stack when:

- fewer than two distinct epochs remain (two products of one transit count once);
- the longest event duration is more than twice the shortest;
- the depths are inconsistent (chi-square p < 0.01).

The stack tests depth consistency across epochs. It does not phase-fold on a
period, select an alias or localize the source. Events with failed
localization are included and named in the stack note.

### Evidence and T4

A weekly T3 target stays an **Unverified lead**. The receipt and the ledger
entry record `route: weekly_rank`, `strict_gates_passed` and the notes.
T4 is unchanged and strict: `campaign.tiers.decide` adds two blockers for any
record whose `promotion.route` is `weekly_rank`, until every strict T2→T3
gate passes and no failed note remains. A campaign or sky record built for a
weekly T3 target must copy the ledger's `promotion` block so that guard
applies.

## Running it

```bash
python tools/run_t3_weekly.py state/t2_triage/results --receipts-dir state/t3_weekly --week 2026-W50
python tools/run_t3_weekly.py state/t2_triage/results --receipts-dir state/t3_weekly \
    --ledger state/t2_triage/t2_triage_ledger.json --apply
```

The receipt `t3-weekly-<week>.json` (`cygnus.t3_weekly_promotion/1`) lists
the policy, every ranked and ineligible target and each promotion with its
notes and stack. `--apply` moves each promoted ledger entry to T3, appends a
`t2-triage-weekly-<week>-b1` transition and keeps the previous entry in
`history`.

## Limits

- A weekly quota promotes the best-ranked targets even in a week with no
  strong lead. The rank and the notes, not the tier, carry the strength of
  the case.
- Stacked S/N from events chosen by the screen keeps the screen's search
  volume; it is not a search-wide false-alarm probability.
- The live viewer shows `promoted_t3_weekly` as its own outcome, separate
  from strict `promoted_t3`.
