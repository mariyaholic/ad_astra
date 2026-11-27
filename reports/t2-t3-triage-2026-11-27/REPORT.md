# TESS v6 Sweep T2-to-T3 Triage, 27 November 2026

This campaign triages all 251 T2 targets produced by the 1,011-target v6 sweep (`sweep-1000-v6-b01` through `sweep-1000-v6-b53`). Zero targets were promoted to T3. All 10 pixel-localized Priority-1 candidates and the 5 cleanest 0/N-null inconclusive runners-up were tested against fresh ExoFOP TOI rows, unmasked catalog-TOI ephemeris recovery across held-out SPOC 120-s sectors retrieved from S3, Lomb-Scargle vs BLS periodograms, and gap-edge / SAP-vs-PDC / background audits. Every tested lead resolved to a known ephemeris drift, secondary eclipse or half-period alias, orbit-gap/PDC ramp artifact, stellar variability/pulsation, or scattered-light excursion.

## Fleet Breakdown (251 T2 Targets)

- **Total v6 T2 targets**: `251` (`229` PC, `22` APC in fresh ExoFOP source rows).
- **T3 Priority 1 (passed difference-image localization, SNR >= 4, outside primary/secondary phase)**: `10`.
- **Known-signal, primary-wing, secondary-eclipse, or sibling-TOI collisions**: `31`.
- **Artifact, failed/inconclusive localization, or weak null**: `210` (including the 5 cleanest 0/N-null runners-up audited in Stage B/C).

## Stress-Tested Top 15 Candidates (All Closed / Falsified)

Depths are reported in ppm (**1 ppt = 1,000 ppm = 0.1%**). Null exceedances `k/N` are empirical counts with finite resolution `1/N`.

| Target | TIC | ExoFOP | Loc | Best Vetted Depth (ppm) | Null (k/N) | Held-Out SPOC Sectors | Final Disposition | Evidence Summary |
| --- | ---: | --- | --- | ---: | --- | ---: | --- | --- |
| TOI-5633.01 | 119131709 | PC | passed | 2921 ± 226 | 0/136 | 1 | Drifted catalog TOI ephemeris | S50 recovers catalog transits (2,767 and 2,377 ppm); S91 catalog epochs are empty (-478 and -210 ppm) while E2 at BJD 2460791.44 matches TOI-5633.01 depth (2,921 ± 226 ppm). ExoFOP also notes possible half-period (~8.64 d). |
| TOI-2627.01 | 262829328 | PC | passed | 17360 ± 1494 | 0/0 | 3 | Drifted catalog TOI ephemeris | All 16 vetted S103/S105 events plus S68 and S104 held-out dips occur at constant phase 0.58–0.63 with 16,400–19,800 ppm depth (matching TOI-2627.01's 16,308 ppm primary). |
| TOI-3346.01 | 6404965 | PC | passed | 4051 ± 520 | 0/215 | 1 | Drifted secondary eclipse / EB | Held-out S94 dips (phase 0.573–0.576, 4,178–4,444 ppm) and S104 E2/E3 dips (phase 0.513–0.515, 5,066–5,632 ppm) track a drifting phase-0.5 eclipse; ExoFOP notes V-shaped transit. |
| TOI-4389.01 | 41387532 | APC | inconclusive | 1770 ± 127 | 0/265 | 1 | Drifted / eccentric secondary eclipse | Held-out S91 dips occur at constant phase 0.624–0.633 (467–643 ppm); ExoFOP notes V-shaped TFOP APC/ST3. |
| TOI-5348.01 | 366527844 | PC | passed | 3865 ± 492 | 0/18 | 3 | Half-period alias / EB | All-sector BLS (S59, S71, S73, S86) recovers P = 1.5534 d (0.503 × P_toi = 3.0890 d) and LS P = 1.541 d with symmetric 13,000 ppm excursions. |
| TOI-145.01 | 265612438 | PC | passed | 3241 ± 728 | n/a | 4 | Orbit-gap / downlink-edge artifact | Catalog TOI (P = 5.13002 d) is unshifted across S68–S105; S68 extra dip (BJD 2460165.20) has min_gap 0.11 d and 0 right-flank cadences; S104 E1 (BJD 2461193.75) has min_gap 0.01 d, 0 left-flank cadences, 52 bad-quality cadences, and PDC 1,859 vs SAP 507 ppm. |
| TOI-3225.01 | 401952328 | PC | passed | 3016 ± 703 | n/a | 3 | Sector-edge artifact | Catalog TOI (P = 9.15095 d) is unshifted across S99–S102; held-out S101 dip (BJD 2461101.36) sits 0.10 d from sector start with 0 left-flank cadences. |
| TOI-6759.01 | 57011946 | PC | passed | 25164 ± 3892 | 0/0 | 1 | PDC sector-edge ramp artifact | Catalog TOI (P = 1.31868 d) is unshifted across S93 and S104; S104 E1 (BJD 2461204.53) sits 0.11 d from sector end with 0 right-flank cadences and opposite PDC (+8,182 ppm) vs SAP (-2,744 ppm) sign. |
| TOI-7062.01 | 23961340 | PC | passed | 720 ± 82 | 6/222 | 0 | Rotational stellar variability | Lomb-Scargle power 0.645 at P = 10.904 d; ExoFOP notes variable host. |
| TOI-4836.01 | 231559817 | PC | passed | 1837 ± 193 | 0/245 | 1 | Stellar variability | Lomb-Scargle peak at P = 2.306 d (power 0.094) with symmetric flux distribution (p0.5 = -5,890 ppm vs p99.5 = +5,536 ppm); ExoFOP notes variable host. |
| TOI-4451.01 | 23229805 | PC | inconclusive | 1095 ± 119 | 0/282 | 4 | Stellar pulsations | 20 repeating 776–999 ppm excursions across S26, S40, S53, S54; ExoFOP notes pulsating star. |
| TOI-1139.01 | 202563254 | PC | inconclusive | 1870 ± 145 | 0/232 | 3 | Stellar pulsations | Symmetric multi-sector excursions; ExoFOP notes pulsating star and weak V-shaped signal. |
| TOI-1239.01 | 154716798 | PC | passed | 930 ± 150 | 30/281 | 4 | Activity / systematics on confirmed planet host | TOI-1239 b (Giacalone+2021); 20 erratic 1,544–11,903 ppm excursions across S26, S47, S53, S59 without a coherent transit depth. |
| TOI-3517.01 | 123007594 | PC | inconclusive | 8907 ± 1022 | 0/130 | 3 | Scattered light / background artifact | E1 (S53) shows SAP_BKG -9.4σ, MOM_CENTR2 -5.3σ, and difference-image centroid offset 111.1 arcsec; E2 (S74) fits negative depth (-5,577 ± 2,596 ppm) with 364 scattered-light flags. |
| TOI-5256.01 | 356146869 | PC | inconclusive | 4648 ± 852 | 0/149 | 0 | Scattered light / background artifact | E1 (S60) shows SAP_BKG +71.1σ and 312 scattered-light flags; E2 (S78) shows 322 scattered-light flags, MOM_CENTR2 +3.0σ, and difference-image centroid offset 207.8 arcsec (2.7σ bootstrap). |

## Pipeline Countermeasures Identified

1. **Orbit/sector gap-edge and SAP-vs-PDC guard**: Requiring both left and right flank coverage (`n_flank >= 15` each, `min_gap >= 0.25 d`) and matching sign/amplitude between SAP and PDCSAP eliminates edge ramps (`TOI-145.01`, `TOI-3225.01`, `TOI-6759.01`).
2. **Stale-ephemeris drift check**: Checking whether the catalog TOI primary transit is recovered in the vetted sector before treating a same-depth shifted-phase dip as an extra planet prevents ephemeris-drift promotions (`TOI-5633.01`, `TOI-2627.01`, `TOI-3346.01`, `TOI-4389.01`).
3. **Half-period and Lomb-Scargle variability guard**: Checking `P_toi / 2` aliases and strong sinusoidal LS power (`TOI-5348.01`, `TOI-7062.01`, `TOI-4836.01`, `TOI-4451.01`) filters variable hosts and equal-depth EBs before pixel vetting.

## Reproduction

- Inventory: `python reports/t2-t3-triage-2026-11-27/run_v6_t2_triage.py` -> [t2_v6_inventory.csv](t2_v6_inventory.csv), [t2_v6_inventory.json](t2_v6_inventory.json)
- Independent-sector verification: `python reports/t2-t3-triage-2026-11-27/run_t3_independent_check.py` -> [t3_independent_checks.json](t3_independent_checks.json)
- Sky record and search log: [sky_record.json](sky_record.json), [SEARCH_LOG.md](SEARCH_LOG.md)
