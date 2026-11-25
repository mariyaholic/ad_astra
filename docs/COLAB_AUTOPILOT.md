# Cygnus autopilot on Colab

## CPU runtime

Open the autopilot notebook in Google Colab and choose **None** for the
hardware accelerator. Create `Cygnus/` in My Drive if you need it. Set
`GIT_REF` to a branch, tag or full 40-character commit SHA on GitHub that
contains your selected recipes. Choose **Run all** and authorize Drive when
Colab prompts you. The checkout, virtual environment and scratch files live on
the Colab VM. Start a fresh runtime when switching refs after delivery.
[Autopilot notebook](../notebooks/cygnus_autopilot_colab.ipynb)

## Recipe and scout selection

Use `cloud/autopilot.yaml` for the default bounded cycle. Use
`cloud/t3_followup.yaml` for follow-up with archival velocity, source
localization and independent-epoch diagnostics where eligible. Use
`cloud/t3_prf.yaml` for crowded-field source localization with a calibrated
pixel response function. The tier runner applies the scientific gates in each
recipe. [Tier contracts](TIERS.md#tier-contracts)

Keep `SCOUT = 'cloud/scout_pilot.yaml'` to scout and acquire a bounded sample
before planning. Set `SCOUT = None` to use the recipe's queue. Set `RUN_NAME` to
a new slug when you change the recipe or scout configuration. To resume after
exit code 75, use the same configuration in the same Colab VM so the tier
runner can reuse its saved state.

## Drive and handbacks

The launcher requires the existing `Cygnus/` folder and pins the storage
route to that folder. Keep all Drive inputs and outputs inside `Cygnus/` and
use paths relative to it. The mounted writer accepts uploads under
`colab_runs/`. The default Colab cache path is `colab_runs/cache/default`.
If no snapshot exists yet, the first run skips the cache restore (`pull_cache`)
and continues. Set `CACHE_PATH = None` to skip Drive cache transfers.
[Storage routes and cache snapshots](STORAGE.md)

Read the final cycle status and incomplete-target list before reviewing the
science. Exit code 0 means the handback was delivered. Exit code 75 means the
tier runner encountered a transient failure. For other exit codes, inspect the
tier output. Automated runs never promote evidence above **Unverified lead**.

From your local Cygnus checkout, verify the handback and import it using the
Drive location printed in Colab. Replace `<id>` with the folder name from that
location, including any partial-run suffix.

```bash
python -m cygnus.tier pull colab_runs/<id> --ingest
```

## Notebook rebuild

Edit the Python cells under `notebooks/autopilot/` and regenerate the notebook
from the repository root. The tests exercise the generated cells offline.

```bash
.venv/bin/python tools/build_autopilot_colab_notebook.py
.venv/bin/python -m pytest -q tests/test_autopilot_colab_notebook.py
```
