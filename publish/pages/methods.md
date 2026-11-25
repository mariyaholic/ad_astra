# Cygnus investigation methods

Cygnus re-examines archival observations for independently testable leads outside standard survey selections. The search covers isolated transits, faint moving sources, unseen companions, diffuse structure and short-lived events.

This compact view summarizes the workflow. Select **Full definitions** for the complete runner, tier, evidence and publication rules. Cygnus maintains both source documents.

## Public candidate and operations records

The public candidate index lists three **Unverified leads**, TOI-224.01, TOI-2666.01 and TOI-3500.02. The event interpretations remain unresolved. Cygnus preserves the rejection records for the retracted pipeline checks TOI-6695.01 and TOI-7610.01. [TOI-224.01](/candidates/CYG-2026-09-TOI224.01/), [TOI-2666.01](/candidates/CYG-2026-09-TOI2666.01/), [TOI-3500.02](/candidates/CYG-2026-09-TOI3500.02/).

The October 2 Colab metadata audit counted 99 saved checkpoints out of 100 requested targets. Of those, 68 earned T0, one earned T1 and 30 earned T2. One checkpoint is missing. Those marks describe checks on saved sky records. Bulk-product review and scientific confirmation require additional work. [Export and scheduler record](/collections/operations-2026-10/).

## Analysis suite

The production runner, `cygnus.multi`, uses a campaign spec to identify targets, archive products, thresholds, vetoes and record checks. It discovers or verifies products, runs resumable steps, records measurements in the ledger and regenerates `sky_record.json`. The original single-archive specs still use `cygnus.campaign`.

Screening starts at T0. Targets advance through T1 repeat-event triage, T2 pixel or FFI vetting, T3 discriminating follow-up and T4 confirmation as they meet the recorded requirements. Tiers describe completed checks. The evidence level records what those checks support about the object.

## Investigation protocol

For each target, record provenance and access, inspect data health, fit a baseline and extract the signal. Audit possible artifacts, check catalogues and literature, compare competing models and seek an independent check. Record the next test that would distinguish the models. Mark unavailable or unrun checks as `not_tested` and retain negative results in the search log.

## Evidence states

Use `passed` when a signal survives a check and `failed` when it fails. Use `inconclusive` when a completed test leaves the question unresolved. Use `not_tested` for an unavailable or unrun test. Only `passed` qualifies as a passed check for evidence review.

The evidence levels are **Unverified lead**, **Vetted candidate**, **Independently supported candidate** and **Established object / phenomenon**. Establishing an object requires evidence beyond the toolkit's output.

## Publication boundary

Cygnus releases research items through published collection manifests. The builder replaces private locations in public documents with placeholders and scans each build for leaks. Private paths, credentials, ledger files and bulky archive products stay private. Published files carry their recorded checksums and source provenance.

## Scope limits

External submissions to catalogues, alert streams, journals or observers require explicit authorization. A high nominal sigma or a missing catalogue match is insufficient to establish a discovery. The current leads have unresolved event interpretations and require further evidence to establish a planet or component orbit. See the campaign records for individual assumptions and limits. [Full definitions](/documents/analysis-suite/).
