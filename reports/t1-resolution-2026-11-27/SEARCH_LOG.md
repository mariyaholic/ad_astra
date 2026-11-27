# Search Log — TESS v6 T1 Conclusive Resolution (2026-11-27)

- **Input set**: All 31 T1 targets from `sweep-1000-v6-b01`..`b53`.
- **Guards applied**: `flank_gap_and_sap_guard`, `ephemeris_drift_guard`, `sinusoidal_variability_guard`, `event_census` engineering shifts, fresh ExoFOP TOI cross-check, and S3 TPF difference-image + 300-draw empirical null on `TOI-6705.01`.
- **Verified SPOC products inspected**: `37` S3-retrieved SPOC 120-s light curves and TPFs.
- **Outcome**: 31/31 conclusively closed ({'CLOSED_WEAK_OR_NO_DIP': 2, 'CLOSED_GAP_OR_SAP_ARTIFACT': 17, 'CLOSED_KNOWN_OR_DRIFTED_TOI': 7, 'CLOSED_STELLAR_VARIABILITY': 1, 'CLOSED_BACKGROUND_OR_CENTROID': 4}); 0 promoted.
