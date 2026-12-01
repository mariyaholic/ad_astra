# T1 catalogue recovery, 2026-12-01

At 01:29–01:35 UTC, anonymous controls in this environment found that SIMBAD's
Strasbourg TAP endpoint and its legacy `simbad.u-strasbg.fr` hostname returned
HTTP 404. The [CDS service notice](https://cds.unistra.fr/) attributes the
current Strasbourg disruption to a cybersecurity incident and recommends
mirrors; it describes services as degraded, so these responses do not establish
that the service has permanently moved. The same notice says the Harvard
SIMBAD mirror contains data ingested through 2026-10-14. The freshness of the
South African mirror was not independently established.

| Probe | Result |
| --- | --- |
| `https://simbad.cds.unistra.fr/simbad/sim-tap/sync` | 404 GET and POST |
| `https://simbad.u-strasbg.fr/simbad/sim-tap/sync` | 404 GET |
| `https://simbad.cfa.harvard.edu/simbad/sim-tap/sync` | GET and POST timed out in 12 s and 10 s controls; later adapter POST timed out at 6 s |
| `https://simbad.idia.ac.za/simbad/sim-tap/sync` | 200 GET and POST; a 30 arcsec cone returned five rows |
| `https://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync` and legacy `tapvizier.u-strasbg.fr` | GET connection timed out at 12 s; current TAP POST connection timed out at 3 s |
| `https://vizier.cfa.harvard.edu/TAPVizieR/tap/sync` and `https://vizier.idia.ac.za/TAPVizieR/tap/sync` | 404 GET at these guessed paths; this does not rule out TAP at another path |
| `https://vizier.cfa.harvard.edu/viz-bin/asu-tsv` and `https://vizier.idia.ac.za/viz-bin/asu-tsv` | 200 GET with one VSX row in the control cone |

The control centre was ICRS RA 279.2347348°, Dec +38.7836889° and radius 30″.
The SIMBAD query was `SELECT TOP 5 main_id,otype,ra,dec FROM basic WHERE
1=CONTAINS(POINT('ICRS',ra,dec),CIRCLE('ICRS',279.2347348,38.7836889,0.0083333))`;
results included `* alf Lyr` at RA 279.234734787025°, Dec 38.783688956244°.
The VizieR query used `-source=B/vsx/vsx`, `-c=279.2347348+38.7836889`,
`-c.rs=30`, `-out=Name,Type,Period,RAJ2000,DEJ2000`, and `-out.max=5`;
the returned row was `alf Lyr`, type `CST`. These are endpoint controls, not
new scientific findings. The native prior-art and multi adapters subsequently
returned five SIMBAD rows via IDIA and one VSX row via CfA for the same cone.
A native empty-control cone at ICRS (0°, +89°), radius 0.01″, returned zero
rows and 24 declared VSX columns through CfA. No survey completeness or
proper-motion inference follows from the empty result.

`priorart.catalogue_audit` now starts at the verified IDIA SIMBAD endpoint and falls back to Harvard and CDS.
`CYGNUS_MIRROR_FIRST=1` retains the explicit Harvard preference. The multi-archive
SIMBAD and default VSX adapters now use bounded failover and retain the endpoint,
query, timestamps, attempts and row-cap indicator. Default VSX falls back to
ASU with all columns; arbitrary VizieR tables remain on TAP. A malformed or
unavailable response is an error, not an empty catalogue. The mirrors are
independent routes to shared catalogues, not independent scientific confirmation.

The tier classifier keeps a lead at T1 when its catalogue cross-match is
inconclusive. A failed VSX guard represents a collision and closes the route;
transport errors are not collisions. The recovery driver treated a zero exit
without a result payload as a failure but previously stored the raw zero in
progress; it now records the effective nonzero exit and leaves the targets
unresolved. Existing retry, incomplete, and event-time gates remain in force.
See `tests/test_catalogue_recovery.py` and `tests/test_run_t1_recovery.py`.

The pointing census counts a missing engineering series as unresolved. A
failed aggregate with zero clean events can include both flagged and untested
events. The recovery driver records the tier returned by the campaign.
Once all four catalogues answer, a lead meeting the other T1 gates can earn
T2 and receive event-specific vetting. A zero-clean summary alone supplies
insufficient evidence for closure. The T2 discovery audit checks each event’s
quality bits and engineering measurements. Pending T1 attempts retain their
configured backoff, and exhausted entries retain their ledger status.

## Original T1 recovery target control

`Cygnus/handbacks/cloud-87259b41936e5803` contains the original TOI-659.01
screen. The source row, lineage, event census and sky record were downloaded
read-only and verified against manifest SHA-256
`f5949640e0909dd03b9d845d7146e53ff707daaee08d3b869146db89e41acf13`.
The source row identifies TIC 48476908 at ICRS RA 150.153861°, Dec −34.681446°;
its own SHA-256 is `8c7521cc15be8cbb9914376df1ed82bb58469c50de23b72bebdbc24b12629b90`.
The original sky record says the four-service cross-match was inconclusive
(three answered, one errored), the SIMBAD and VSX object guards were not tested
because their primary services failed, and the pointing and quality census
failed with eight persistent events and zero clean. Its SHA-256 is
`8fdd514977508b3a5c9cfeabbb2ce4f65b1c0dedf862dee8e592b7485973c7e7`.

A fresh position-only 30″ audit on 2026-12-01 01:44:52–01:45:04 UTC returned
four answered services: NASA Exoplanet Archive `pscomppars` zero rows; its TOI
table two rows, TOI-658.01 (TIC 48476907, disposition FP) and TOI-659.01
(TIC 48476908, disposition PC); VSX zero rows via Harvard ASU after CDS timed
out; SIMBAD five rows via IDIA after CDS 404 and Harvard timeout, including
both TOIs and HD 86876 A/B. Full ADQL, ASU parameters, endpoint attempts,
timestamps, and returned rows are in the
[control receipt](T1_TOI659_CATALOGUE_CONTROL_2026-12-01.json). The nearby TOI
and stellar multiplicity make blending and event identity important follow-up
questions. A zero-row catalogue answer is limited by its coverage and freshness;
no source-identity or event-time audit is cleared by this positional control.
The two TOI rows report periods 4.7192734 and 4.7192771 days and reference
mid-times separated by 0.000182 day (15.7 seconds). Their near-coincident
ephemerides warrant an event-time and component-localization review; the
positional match and close ephemerides do not establish the source of any event.
The native multi SIMBAD and VSX adapters also returned five and zero rows,
respectively, for this same 30″ control after their primary failures.

This is a query control, not a rerun of the original screen or a new tier
decision. The original failed pointing and quality census, event attribution,
other checks and science outputs remain unchanged; no target is promoted or
closed based on the new catalogue results alone.

At 01:55:08 UTC the final default configuration was tested again on TOI-659.01
with `CYGNUS_MIRROR_FIRST` unset. Both `catalogue_audit` and the multi-archive
`SimbadAdapter.discover` returned five rows on their first and only attempt,
using `https://simbad.idia.ac.za/simbad/sim-tap/sync`. Their respective queries
select the four basic identity columns and, for the adapter, proper motions and
angular separation. These later controls supersede the earlier CDS-first timing
observations above; the earlier attempt history remains part of the record.
