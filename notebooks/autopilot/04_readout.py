import json
import re
from pathlib import Path

EVIDENCE_REMINDER = 'Automated runs never promote evidence above Unverified lead.'


def load_cycle_summary(repo_dir, run_name=None):
    """Summarize a saved cycle and its local handback, if one was packed."""
    repo_dir = Path(repo_dir).resolve()
    base = repo_dir / 'state/tier_cycles'
    if run_name is not None and (not isinstance(run_name, str)
                                 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,120}', run_name)):
        raise ValueError('Expected a cycle name, without a directory path')
    if not base.is_dir():
        return None

    directories = [base / run_name] if run_name is not None else base.iterdir()
    receipts = []
    for directory in directories:
        for filename in ('CYCLE.json', 'cycle.json'):
            path = directory / filename
            if path.is_file():
                receipts.append(path)
                break
    if not receipts:
        return None
    path = max(receipts, key=lambda receipt: (receipt.stat().st_mtime_ns, receipt.parent.name))
    cycle = json.loads(path.read_text(encoding='utf-8'))
    steps = cycle.get('steps', {})
    step_states = {step: row['state'] for step, row in steps.items()}
    delivery = steps.get('deliver', {})
    run = steps.get('run', {})
    if step_states.get('deliver') == 'done':
        retryable = step_states.get('run') == 'partial' and (run.get('failure') or {}).get('retryable') is True
        exit_state = 'transient_retryable' if retryable else 'delivered'
    elif 'blocked' in step_states.values():
        exit_state = 'blocked'
    else:
        exit_state = 'in_progress'

    handback_id = (delivery.get('ingest') or {}).get('id')
    incomplete = None
    capsule = steps.get('report', {}).get('capsule')
    if capsule:
        handback_path = (repo_dir / capsule / 'HANDBACK.json').resolve()
        if not handback_path.is_relative_to(repo_dir):
            raise ValueError('The handback receipt path leaves the checkout')
        if handback_path.is_file():
            handback = json.loads(handback_path.read_text(encoding='utf-8'))
            handback_id = handback_id or handback['id']
            incomplete = sorted(target for target, row in handback['targets'].items() if row['status'] != 'completed')

    return {
        'cycle_name': cycle.get('name', path.parent.name),
        'exit_state': exit_state,
        'steps_completed': [step for step, state in step_states.items() if state == 'done'],
        'step_states': step_states,
        'handback_id': handback_id,
        'drive_location': delivery.get('location'),
        'incomplete_targets': incomplete,
        'evidence_reminder': EVIDENCE_REMINDER,
    }


if __name__ == '__main__' and not globals().get('CYGNUS_TEST_MODE'):
    cycle_name = globals()['CYCLE_NAME']
    run_status = globals()['RUN_STATUS']
    READOUT = load_cycle_summary(globals()['REPO_DIR'], cycle_name)
    if READOUT is None:
        print(f'No cycle receipt was saved for {cycle_name}.')
        print(EVIDENCE_REMINDER)
    else:
        READOUT['exit_state'] = run_status['status']
        stale_previous_delivery = run_status['status'] == 'blocked' and READOUT['step_states'].get('deliver') == 'done'
        if stale_previous_delivery:
            READOUT['stale_previous_delivery'] = True
            print('The rerun was blocked. The saved handback belongs to an earlier completed cycle.')
        print(json.dumps(READOUT, indent=2))
        if READOUT['drive_location'] and not stale_previous_delivery:
            print(f"To verify and ingest locally, run python -m cygnus.tier pull {READOUT['drive_location']} --ingest")
    if run_status['status'] == 'transient_retryable':
        print('Rerun the cycle in this runtime with the same configuration to resume the saved work.')
    elif run_status['status'] == 'blocked':
        raise RuntimeError(f"Cycle {cycle_name} was blocked with exit code {run_status['exit_code']}. See the tier output.")
