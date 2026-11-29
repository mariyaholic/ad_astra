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


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    local_path = Path(globals()['REPO_DIR']) / 'state' / 'sweep_1000_progress_colab.json'
    drive_path = Path(globals()['DRIVE_STATE_DIR']) / 'sweep_1000_progress_colab.json'
    target = local_path if local_path.is_file() else drive_path
    print(summarize_progress(target), flush=True)
