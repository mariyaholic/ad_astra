# Cygnus voice

## Traits

- **Measured.** State the evidence level and the scope of each result.
- **Exact.** Name the observation, check or instrument. Give the date, unit and uncertainty where they affect interpretation.
- **Transparent.** State failed and incomplete checks in the record. Describe the next test when one is available.
- **Plain.** Use active verbs, concrete subjects and sentence case.

## Rules

1. Substantiate each claim before publication. Use the published source, campaign record or check that supports the claim at the stated precision and scope. Keep quantities with their units, such as `120 s`, `10 m/s` and `0.618 arcsec`. Use ISO 8601 UTC timestamps with `Z` for operational records and name the time standard for scientific observations.
2. Keep missing values missing. Use `not recorded` for absent metadata and `not tested` for an unavailable or unrun check. Use zero only for a measured value or count.
3. Follow ADR-0062. Name the subject at first mention, state the result directly and use headings that name the section's contents.

| Use | Avoid |
| --- | --- |
| measured | breakthrough |
| recorded | mysterious |
| unresolved | groundbreaking |

## Examples from the site

1. “Archival astronomy research records” is the About headline. It names the material readers can browse. [About](/about/).
2. “Targets shown” labels the explorer setting that controls which targets appear. [Sky explorer](/).
3. “The public candidate index lists three **Unverified leads**, TOI-224.01, TOI-2666.01 and TOI-3500.02.” The sentence states the current count, status and names. [Methods](/methods/).
4. “S35/S99 V-shaped dips persist under independent baseline choices.” The sentence gives the observed shape and the test it survived. [Candidate collection](/collections/cygnus-candidates-2026-09/).
5. “Colab compute-unit consumption is unrecorded and the remaining 900 queued targets await execution.” The run record gives the limits of coverage. [Colab batch run record](/documents/colab-p01-runs/).

## Tone by surface

| Surface | Formal to casual | Serious to funny | Respectful to irreverent | Matter-of-fact to enthusiastic |
| --- | --- | --- | --- | --- |
| Sky explorer HUD | Conversational control labels | Serious | Respectful and brief | Matter-of-fact about selection and visibility |
| Candidate dossier | Formal research prose | Serious | Respectful of prior measurements and uncertainties | Matter-of-fact about the signal, checks and evidence level |
| Methods and docs | Neutral to formal | Serious | Respectful and instructional | Matter-of-fact about requirements and scope |
| Error and empty states | Direct everyday language | Serious | Respectful and action-oriented | Matter-of-fact about the state and any available action |
