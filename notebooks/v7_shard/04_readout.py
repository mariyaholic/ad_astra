import json
from pathlib import Path


def summarize_progress(progress_path):
    """Return a concise text summary of the persisted shard progress JSON."""
    path = Path(progress_path)
    if not path.is_file():
        return 'No progress file recorded yet.'
    data = json.loads(path.read_text(encoding='utf-8'))
    shard = data.get('shard') or {}
    shard_label = f"{shard.get('index', '?')}/{shard.get('total', '?')}" if shard else '1/1'
    lines = [
        f"Shard: {shard_label}",
        f"Updated UTC: {data.get('updated_utc', 'unknown')}",
        f"Processed targets: {data.get('processed_targets', 0)} / {data.get('target_goal', 0)}",
        f"Tier totals: {data.get('tier_totals', {})}",
        f"Incomplete total: {data.get('incomplete_total', 0)}",
        f"Batches logged: {len(data.get('batches', []))}",
    ]
    recent = data.get('batches', [])[-10:]
    if recent:
        lines.append('Recent batches:')
        for row in recent:
            lines.append(
                f"  - {row.get('cycle')}: exit={row.get('exit_code')} "
                f"counts={row.get('counts', {})} location={row.get('location')}"
            )
    return '\n'.join(lines)


def summarize_triage(progress_path):
    """Summarize the current inventory and cumulative triage batch dispositions."""
    from collections import Counter

    path = Path(progress_path)
    if not path.is_file():
        return 'No T2 triage batches recorded yet.'
    batches = json.loads(path.read_text(encoding='utf-8')).get('batches', [])
    if not batches:
        return 'No T2 triage batches recorded yet.'
    dispositions, counts = Counter(), Counter()
    for row in batches:
        dispositions.update(row.get('transitions', {}).get('dispositions', {}))
        counts.update(row.get('counts', {}))
    elapsed = sum(row.get('elapsed_s', 0) for row in batches)
    archival_ceiling_count = dispositions.get('t2_archival_ceiling', 0)
    lines = [
        f'T2 triage recorded {elapsed:.1f} s across {len(batches)} timed batches (inventory setup excluded).',
        f"Latest inventory buckets {batches[-1].get('inventory_buckets', {})}",
        'Cumulative attempts across all batches',
        f"T2 → T3 promotions {counts['T3']}, closures {counts['closed']}, "
        f"held at T2 {counts['T2']} (archival ceiling parked: {archival_ceiling_count}), incomplete attempts {counts['incomplete']}.",
        f'Dispositions {dict(sorted(dispositions.items()))}',
    ]
    latest = {}
    for batch in batches:
        for target in batch.get('targets', []):
            if target.get('tier') != 'incomplete':
                key = target.get('tic') or target.get('slug')
                if target.get('tic'):
                    latest.pop(target.get('slug'), None)
                latest[key] = target.get('tier')
    if latest:
        lines.append(f"Latest settled tier per identity {dict(Counter(latest.values()))}")
    diagnostics = batches[-1].get('diagnostics', {}).values()
    if diagnostics:
        availability = Counter(row.get('availability', 'unrecorded') for row in diagnostics)
        sectors = sum(row.get('analyzed_sectors', 0) for row in diagnostics)
        lines.append(f"Latest batch Stage B availability {dict(availability)}, sectors analyzed {sectors}.")
    for row in batches[-10:]:
        lines.append(f"  {row['cycle']} ran for {row['elapsed_s']:.1f} s and recorded {row['counts']}.")
    return '\n'.join(lines)


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    if globals()['CONFIG']['MODE'] == 't2_triage':
        local_path = Path(globals()['TRIAGE_LOCAL_DIR']) / 't2_triage_progress.json'
        drive_path = Path(globals()['DRIVE_STATE_DIR']) / local_path.name
        print(summarize_triage(local_path if local_path.is_file() else drive_path), flush=True)
    else:
        local_path = Path(globals()['REPO_DIR']) / 'state' / 'sweep_1000_progress_colab.json'
        drive_path = Path(globals()['DRIVE_STATE_DIR']) / 'sweep_1000_progress_colab.json'
        target = local_path if local_path.is_file() else drive_path
        print(summarize_progress(target), flush=True)
