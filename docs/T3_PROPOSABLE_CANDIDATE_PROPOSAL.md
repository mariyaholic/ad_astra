# Proposal: T3 as a proposable-candidate tier

Status: proposal for review, 2026-12-11. No code, ledger or gate changes come
with this document. It builds on the draft weekly rank route in
[T3_WEEKLY_PROMOTION.md](T3_WEEKLY_PROMOTION.md) (PR #87).

## Proposed tier system

```mermaid
flowchart TD
    T0["T0 screen<br/>every target"] -->|persistent repeat event| T1["T1 triage<br/>aliases, event nulls, Gaia"]
    T1 -->|T1 gates unchanged| T2["T2 vet<br/>pixels, injection, held-out sectors"]

    T2 --> SNR{"best event S/N ≥ 4?"}
    SNR -->|no| STACK["Multi-epoch stack (#87)<br/>all open dips at distinct epochs,<br/>inverse-variance, depth χ² p ≥ 0.01"]
    STACK -->|stacked S/N ≥ 4| KILL
    STACK -->|refused or S/N < 4| FLOOR["closed:<br/>below detection floor"]
    SNR -->|yes| KILL

    subgraph KILLS["Kill checks: a failure shows the signal is wrong"]
        KILL{"known signal?<br/>catalogue / secondary eclipse /<br/>host-variability minimum"}
        KILL -->|no| BG{"background guard<br/>failed?"}
        BG -->|no| NOISE{"noise guard failed?<br/>red noise / detrending"}
    end
    KILL -->|yes| CLOSED["closed with<br/>rejection note"]
    BG -->|yes| CLOSED
    NOISE -->|yes| CLOSED

    NOISE -->|no| T3["T3 proposable candidate<br/>evidence: Unverified lead until review"]
    NOTES["Notes, not blockers:<br/>no guarded second sighting · crowding ·<br/>inconclusive localization · unreviewed prior art ·<br/>more than one alias · other inconclusive checks"] -.-> T3

    T3 --> QUEUE["Weekly ranked queue (#87)<br/>passed gates ↓, notes ↓, S/N ↓<br/>top N per ISO week get the T3 tool budget"]
    QUEUE --> TOOLS["T3 tools: PRF source fit,<br/>RV and archive-spectra probes"]
    TOOLS --> REVIEW{"human review<br/>REVIEW_SIGN_OFF.json"}
    REVIEW -->|reject| CLOSED
    REVIEW -->|hold| T3

    REVIEW -->|promote| T4GATE{"T4 strict:<br/>independent recovery in data not used for discovery<br/>(held-out sector, other instrument or archive frame),<br/>passed localization, passed injection recovery,<br/>every strict T2→T3 gate passed, no failed note"}
    T4GATE -->|all pass| T4["T4 independently supported candidate"]
    T4GATE -->|any open| T3
```

### What changes

| Item | Today | Proposed |
| --- | --- | --- |
| T3 meaning | passed all nine strict triage gates | **proposable candidate**: survived every kill check |
| What blocks T3 | any unmet strict gate | only a failed kill check: known signal, failed background guard, failed noise guard, S/N below 4 (best event and stack) |
| Missing second sighting, crowding, inconclusive results | block T3 | recorded as notes on the T3 entry |
| Near misses under S/N 4 | closed below the detection floor | the #87 stack is the route back: a stacked S/N of 4 or more re-enters the kill checks |
| Weekly ranked promotion (#87) | decides which held T2 targets enter T3 | orders the T3 queue: the top N per week get the costly T3 tools |
| T4 | strict | unchanged and strict; weekly or kill-check entries also need every strict gate passed and no failed note |

### Changes #87 would need

#87 currently records every failed check as a note, so a target with a failed
background guard can still rank into T3. Under this proposal the kill checks
would run before ranking: a failed kill check closes the target with a
rejection note, and only kill-check survivors are ranked. The stack, the notes
and the strict T4 guard stay as they are.

### Evidence labels

A tier records which checks ran. Evidence labels follow `AGENTS.md`: a T3
proposable candidate stays an Unverified lead until a human review signs it
off. Any list of proposable candidates published outside the repository
(a catalogue, an alert or a paper) needs your specific authorization.

## Counts under the proposed T3 checks

### Swarm-2 batch, 2026-12-08 (60 held T2 targets)

Sources: `reports/t2-triage-swarm2-2026-12-08/inventory.csv` and
`reports/dr4-t2-astrometry-2026-12-10/results.json` (S/N from each triage
receipt's best event).

- 37 of 60 reach S/N ≥ 4 on the best event. None of the 37 has failed
  localization, but only 3 passed it: 17 are inconclusive and 17 are not
  tested. "37 pass S/N and localization" holds only if inconclusive or
  untested localization counts as a pass.
- The per-target noise and background guard states sit in the 2026-12-08
  triage receipts (`state/t2_triage/reports/t2-triage-v7-b41` to `b47`),
  which stayed in the producing cloud worktree. The Drive ledger
  (`t2_triage_ledger.json`, modified 2026-12-06) and the Drive report
  folders end at `t2-triage-v7-b40`, before this batch. Those states could
  not be read for 32 of the 37.
- Four of the 37 fail a kill check on recorded evidence and a fifth
  (TOI-2739.01) likely fails one. None of the 37 is shown to pass every kill
  check. **Pass count: not determinable from the records available here; at
  most 33, or 32 if TOI-2739.01's collision is confirmed.**

<!-- table generated from the two source files above -->
| Target | TIC | S/N | Localization | Gaia DR4 class | Kill checks |
| --- | ---: | ---: | --- | --- | --- |
| TOI-6652.01 | 283884522 | 71.1 | not tested | explained by stellar variability | fails: dip is a minimum of a 4.96 d host modulation |
| TOI-6405.01 | 142908390 | 27.5 | inconclusive | binarity competitor | noise and background states not readable here |
| TOI-5169.01 | 350023518 | 26.8 | inconclusive | explained by stellar variability | fails: dip lies at a minimum of an 8.08 d host modulation |
| TOI-1784.01 | 241196395 | 22.7 | inconclusive | binarity competitor | noise and background states not readable here |
| TOI-991.01 | 7561203 | 21.4 | not tested | binarity competitor | noise and background states not readable here |
| TOI-4767.01 | 157127081 | 20.4 | inconclusive | no dr4 constraint | noise and background states not readable here |
| TOI-2739.01 | 319473643 | 19.8 | passed | binarity competitor | likely fails: Stage A bucket `KNOWN_OR_SECONDARY` (collision type not recorded) |
| TOI-5117.01 | 26469462 | 15.9 | inconclusive | variability competitor | noise and background states not readable here |
| TOI-4625.01 | 58472992 | 15.6 | not tested | binarity competitor | noise and background states not readable here |
| TOI-1703.01 | 453387619 | 15.5 | inconclusive | variability competitor | noise and background states not readable here |
| TOI-5552.02 | 3224605 | 13.8 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-680.01 | 335499997 | 12.7 | passed | binarity competitor | fails: Stage A background failed |
| TOI-3050.01 | 302003748 | 12.6 | inconclusive | binarity competitor | noise and background states not readable here |
| TOI-5106.01 | 59351345 | 10.8 | not tested | binarity competitor | noise and background states not readable here |
| TOI-5084.01 | 438260486 | 9.8 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-5042.01 | 282221346 | 9.7 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-2914.01 | 90127880 | 9.7 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-4590.01 | 154923406 | 9.6 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-5881.01 | 360142739 | 9.0 | inconclusive | binarity competitor | noise and background states not readable here |
| TOI-6074.01 | 99896567 | 8.4 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-2305.01 | 232079930 | 8.2 | inconclusive | binarity competitor | noise and background states not readable here |
| TOI-6214.01 | 314088020 | 7.9 | inconclusive | binarity competitor | noise and background states not readable here |
| TOI-196.01 | 234519192 | 7.9 | inconclusive | no dr4 constraint | noise and background states not readable here |
| TOI-7398.01 | 122706449 | 7.9 | not tested | binarity competitor | noise and background states not readable here |
| TOI-5814.01 | 427041513 | 7.9 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-2043.01 | 346929661 | 7.3 | inconclusive | variability competitor | noise and background states not readable here |
| TOI-2810.01 | 80682484 | 5.6 | passed | no dr4 constraint | fails: red noise and detrending failed |
| TOI-1063.01 | 406976746 | 5.1 | inconclusive | variability competitor | noise and background states not readable here |
| TOI-6458.01 | 2507547 | 4.9 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-4171.01 | 362223355 | 4.7 | inconclusive | no dr4 constraint | noise and background states not readable here |
| TOI-3633.01 | 429218084 | 4.7 | inconclusive | binarity competitor | noise and background states not readable here |
| TOI-6500.01 | 72806004 | 4.4 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-4967.01 | 243476396 | 4.3 | inconclusive | binarity competitor | noise and background states not readable here |
| TOI-3945.01 | 336824844 | 4.2 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-5652.01 | 232628532 | 4.2 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-6138.01 | 352892371 | 4.2 | not tested | no dr4 constraint | noise and background states not readable here |
| TOI-3195.01 | 332880327 | 4.2 | inconclusive | binarity competitor | noise and background states not readable here |

To finish the count, run `tools/run_t3_weekly.py` (or read
`discovery.best_event.checks`) against the b41–b47 `TRIAGE.json` files in
the worktree that produced them.

### v6 sweep, 2026-11-27 (251 T2 targets)

Source: `reports/t2-t3-triage-2026-11-27/t2_v6_inventory.json`, best event per target.

| Step | Definition used | Targets |
| --- | --- | ---: |
| Known-signal check | `secondary_check` not failed | 246 |
| S/N floor | S/N ≥ 4 | 57 |
| Noise guard | `red_noise` passed | 16 |
| Noise guard (stricter) | `red_noise` and `detrending` passed | 15 |
| Background guard | the above and `bg` passed | 2 |

The figures quoted for the proposal (246, 57, 13, 3) match through the S/N
step. The noise and background steps do not reproduce from this inventory
with the definitions above. The two survivors, TOI-5633.01 and TOI-2627.01,
were closed in that report as drifted catalogue TOI ephemerides, so the
known-signal check catches both once the ephemeris refit runs.
