# TOI-2191.01 event review

The handback closed the additional-signal interpretation after its ephemeris comparison failed. The table repeats the test against the November receipt.

| Event | BJD_TDB | Exact TOI | O−C (h) | Half-window (h) | Overlap |
|---|---:|---|---:|---:|---|
| E1 | 2459048.100141 | TOI-2191.01 | -30.820 | 1.595 | no |
| E2 | 2460886.509104 | TOI-2191.01 | -3.846 | 17.440 | yes |
| E3 | 2460894.111105 | TOI-2191.01 | -13.951 | 17.690 | yes |
| E4 | 2460898.547840 | TOI-2191.01 | -3.747 | 17.723 | yes |
| E5 | 2460902.558854 | TOI-2191.01 | -3.759 | 17.576 | yes |
| E6 | 2461207.408974 | TOI-2191.01 | -4.404 | 20.326 | yes |
| E7 | 2461211.416858 | TOI-2191.01 | -4.492 | 20.359 | yes |
| E8 | 2461215.426100 | TOI-2191.01 | -4.547 | 20.393 | yes |
| E9 | 2461223.445903 | TOI-2191.01 | -4.626 | 20.279 | yes |
| E10 | 2461227.459947 | TOI-2191.01 | -4.566 | 20.313 | yes |
| E11 | 2461231.470097 | TOI-2191.01 | -4.599 | 20.528 | yes |
| reference | 2459037.349452 | TOI-2191.01 | -0.006 | 2.142 | yes |

The half-window adds the two transit half-durations and three propagated ephemeris uncertainties, assuming zero covariance. A timing overlap is compatible with the published sequence. Exact identity requires individual midtimes and a timing-variation assessment.

| Event | Product | BJD_TDB | Offset from photocenter (arcsec) | Bootstrap ratio | Offset from star (arcsec) |
|---|---|---:|---:|---:|---:|
| E7 | `tess2026164183000-s0105-0000000262471759-0307-s_lc.fits` | 2461211.416858 | 140.57 | 4.07 | 4.45 |
| E11 | `tess2026164183000-s0105-0000000262471759-0307-s_lc.fits` | 2461231.470097 | 7.73 | 8.03 | 147.65 |

The photocenter offsets can reflect blended light, pointing or registration. A specific contaminating star requires a registered source fit.

[Source vetting](../../../../docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06/campaigns/toi-2191-01/vetting/VETTING.md) · [Campaign measurements](../../t2_fleet_triage.json)
