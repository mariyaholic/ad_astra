"""Regenerate sky_record.json for the Gaia DR4 astrometry pass from results.json and queries.json."""
import collections
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RID = HERE.name
POSITION_SOURCE = ("ExoFOP-TESS TOI row carried by the swarm-2 handback "
                   "(Gaia DR2 positions at epoch J2015.5)")
LC_SHA256 = {
    "tess2019226182529-s0015-0000000099896567-0151-s_lc.fits": "2dc1499151c6de6d6c909132df0bb8bb6f5fd2bf1f4b9cde2a1167859dfda4da",
    "tess2019279210107-s0017-0000000283884522-0161-s_lc.fits": "bc0a3dace10343613f3d2bdaeac1ff658b7ce72cdaa83d4721e99d386f06da42",
    "tess2019306063752-s0018-0000001884091865-0162-s_lc.fits": "d4bb7421b53e1c4f3dde1daec4b6896b251209104de3b08226dcfc71da419d31",
    "tess2021065132309-s0036-0000000080682484-0207-s_lc.fits": "a20d2231a6e8a4b2878a2af710af42c2b8e3b924e28b14201bf79d8a25d849f4",
    "tess2021146024351-s0039-0000000406976746-0210-s_lc.fits": "7b529639aa0703c6d46198774d7d4af262bde2821b9216173b509e33963e4d2f",
    "tess2021232031932-s0042-0000000438260486-0213-s_lc.fits": "9481bedc7ad8b079ac696b5a021174fbf67c8bf30a961583dc7458f4599d5d96",
    "tess2021336043614-s0046-0000000350023518-0217-s_lc.fits": "120c8b889ea4cb30543cec8300d4cb0eb5170eb2c03a36871ef201081844c6f1",
    "tess2022357055054-s0060-0000000453387619-0249-s_lc.fits": "3bb42c4c773f41c768e60e106b531db367ecf3e11d335a507aa3a8d22272e3ab",
    "tess2023153011303-s0066-0000000282221346-0260-s_lc.fits": "1ff3bf5c3da1b92a8ea55b2df0ca301680c49532d9569ea783429dbfa4fbd44e",
    "tess2023289093419-s0071-0000000003224605-0266-s_lc.fits": "afe3fb01a6aa215978d8ea5bb9f02b6916cf349b1b69ba2e8c1001eb812e146a",
    "tess2023315124025-s0072-0000000026469462-0267-s_lc.fits": "e93bed0ac688756f314ffaedf24992e65411871a74ccfe55d8aa8b6ccb1457ce",
    "tess2024274222008-s0084-0000000346929661-0281-s_lc.fits": "e005769dcfaab3cd62a977cd1f56ee6876a8205bdaa18f8537db5e3096e81066",
    "tess2026060005000-s0101-0000000304690618-0303-s_lc.fits": "f3cc4d2bb3f88ca51bd49a6e73fdb307d46227c6cd591760827d1f05791d8dcb",
}


def main():
    results = json.loads((HERE / "results.json").read_text())["results"]
    queries = json.loads((HERE / "queries.json").read_text())
    classes = collections.Counter(r["verdict"]["class"] for r in results)

    targets = [{"name": r["name"], "ra_deg": r["ra_deg"], "dec_deg": r["dec_deg"], "frame": r["frame"],
                "epoch": r["epoch"], "position_source": POSITION_SOURCE} for r in results]

    products = []
    for q in queries:
        if q.get("service", "").startswith("ESA Gaia") and q.get("status") == "ok":
            table = q["query"].split(" FROM ")[1].split()[0]
            products.append({"id": f"{table} query returning {q['rows']} rows (queries.json)",
                             "archive": "ESA Gaia archive", "sha256": q["sha256"]})
    products.append({"id": "TIC 8.2 rows for TIC 122706449, 35483319, 58472992 and 441797394 (IV/39/tic82)",
                     "archive": "CDS VizieR (CfA mirror)"})
    for name, sha in sorted(LC_SHA256.items()):
        products.append({"id": name, "archive": "MAST", "sha256": sha})

    bounded = [r for r in results if ((r.get("sensitivity") or {}).get("astrometric_bound") or {}).get("applies")]
    orbits = sum(len(r["dr4_orbits"]) for r in results)
    checks = [
        {"name": "Gaia DR3 to DR4 identity", "state": "passed",
         "note": "60 of 60 hosts have one probable DR4 match in gaiadr4.dr3_neighbourhood; 14 DR3 identities came from a 2 arcsec cone because the triage receipt had no Gaia file."},
        {"name": "DR4 eclipsing-binary ephemerides of the host and neighbours within 42 arcsec", "state": "passed",
         "note": "One DR4 binary (3449035214604227840, 36.1 arcsec from TOI-5552.02) has a broad eclipse window containing the dip; its predicted eclipses in the same sector dim the target far less than the dip, so it does not explain it. No other host has a DR4 binary within two TESS pixels."},
        {"name": "DR4 orbit period inside the dip's duration-allowed period range", "state": "passed",
         "note": f"{orbits} orbital solutions on 10 hosts; none has a period inside its dip's range."},
        {"name": "DR4 orbit conjunction timing at the dip", "state": "inconclusive",
         "note": "No orbit predicts its conjunctions to within 5% of a cycle at the dip epoch, and the origin of DR4 t_periastron was not fixed by a control; both candidate origins give the same states."},
        {"name": "DR4 orbit at the TOI period", "state": "failed", "reported_as": "binarity competitor",
         "note": "TOI-2739.01, TOI-3050.01 and TOI-1784.01 carry DR4 SB1 orbits at the TOI period (K1 31.7-41.4 km/s); TOI-6405.01 carries an alternative astrometric orbit at the TOI period. The TOI signals on these hosts come with stellar-mass companions."},
        {"name": "DR4 planetary-transit ephemeris", "state": "inconclusive",
         "note": "TOI-4128.01 is a DR4 transit candidate at the TOI period; its dip falls at phase 0.515 of the DR4 ephemeris, where a secondary eclipse would fall."},
        {"name": "DR4 binarity indicators (RUWE, multi-peak images, acceleration, orbits)", "state": "inconclusive",
         "reported_as": "binarity competitor",
         "note": f"{classes.get('binarity_competitor', 0)} hosts carry at least one indicator; these compete with a new body on the host but do not explain the dip."},
        {"name": "Host modulation at the dip (hosts with an informative astrometric bound)", "state": "failed",
         "reported_as": "explained",
         "note": "TOI-6652.01 and TOI-5169.01 dips are minima of 4.96 d and 8.08 d modulations; five more hosts show strong modulation without a timing match."},
        {"name": "DR4 astrometric companion bound on the dip's allowed orbits", "state": "passed",
         "note": f"{len(bounded)} hosts have a clean DR4 single-star solution and a duration-allowed range reaching 30 d or more; the companion masses giving a 1 mas photocentre orbit are tabulated in the report."},
        {"name": "Astrometric detection of a planetary-mass companion", "state": "not_tested",
         "note": "A Jupiter-mass companion on any allowed orbit moves these hosts by far less than DR4's sensitivity; DR4 cannot test the dips' planetary interpretation."},
        {"name": "Localization, crowding and independent repeat of the dips", "state": "not_tested",
         "note": "Outside this pass; the triage receipts keep their earlier states."},
    ]
    record = {
        "schema": "cygnus.sky_record/1",
        "id": RID,
        "title": "Gaia DR4 binarity and astrometry tests of 60 T2 dips, 10 December 2026",
        "kind": "archival follow-up of T2 triage events",
        "status": "completed",
        "outcome": "bounded_null",
        "evidence": None,
        "date": "2026-12-10",
        "summary": ("Gaia DR4 eclipsing-binary ephemerides, orbits, transit ephemerides and binarity indicators "
                    "were compared with the 60 swarm-2 T2 dips. None of the dips is a DR4 eclipse or orbital "
                    "conjunction. Host modulation explains the two strongest long dips (TOI-6652.01, TOI-5169.01); "
                    "23 hosts carry DR4 binarity indicators; 27 clean hosts bound dark companions on the "
                    "dips' allowed orbits. No dip moved toward T3."),
        "spec": None,
        "report": f"reports/{RID}/REPORT.md",
        "search_log": f"reports/{RID}/SEARCH_LOG.md",
        "targets": targets,
        "products": products,
        "checks": checks,
    }
    (HERE / "sky_record.json").write_text(json.dumps(record, indent=1) + "\n")
    print(dict(classes))


if __name__ == "__main__":
    main()
