# Development and experiment workflow

The Python tests run on GitHub Actions for pushes, pull requests, and manual
runs. The matrix covers Python 3.10 and 3.12 on GitHub-hosted Linux and macOS.
This checks compatibility on those runners; it does not replace testing on the
Mac used for experiments. GitHub Actions may not have run yet after the first
push. Check the Actions tab for its actual result.

From the repository root, set up an environment and run the suite:

```bash
python3 -m venv .venv-research
source .venv-research/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

The version ranges in requirements.txt allow dependencies to change. For each
research run, keep a snapshot of the environment and the commit used, along
with the experiment output. For example, after choosing a new output directory:

```bash
mkdir -p logs/replay_run_01
python --version > logs/replay_run_01/python-version.txt
python -m pip freeze > logs/replay_run_01/packages.txt
git rev-parse HEAD > logs/replay_run_01/commit.txt
git status --short > logs/replay_run_01/git-status.txt
```

Run the experiment with `--output logs/replay_run_01` and save its configuration,
arrival, task, and decision traces. The benchmark may overwrite files in its
output directory: use a new directory for every run. Record OS, hardware,
power settings, background load, and any deviations from the planned procedure
as well. `git status` records filenames, not the contents of uncommitted
changes; use a clean, committed code version for a final experiment or preserve
an exact patch with the artifacts. Review files before sharing them publicly.

The replay experiment is a single-process pilot. CI success establishes that
the tests passed on the specified runners; it does not establish performance,
resource savings, or accuracy of the reduced-fidelity tasks. Timing from a
shared CI runner is not the target-machine benchmark. The user chooses when
to commit, tag, publish artifacts, and push changes.
