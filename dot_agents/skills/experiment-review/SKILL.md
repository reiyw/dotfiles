---
name: experiment-review
description: Run a mandatory pre-experiment cross-model review of hypothesis, experimental design, pilot evidence, and execution manifest using exp-gate before launching long (>30 min), array/sweep, or Colab experiments.
---

# Pre-experiment cross-model review

Use this skill before launching any experiment expected to take > 30 minutes, any array/sweep job, or any remote Colab VM execution. Mechanical enforcement is handled by `exp-gate`; reviewer selection and handling follow `cross-model-review` and `evidence-oriented-code-review`.

## 1. Write the Plan block

Create or append a bounded plan block (`exp-gate init-plan <id>`):

- On hosts with `~/vaults/homelab` (when the project is allowed in the vault per `AGENTS.md`): append the block inside `~/vaults/homelab/exp/<project>/<group>.md`. Frontmatter updates and journal entries outside `<!-- exp-gate:begin ... -->` / `<!-- exp-gate:end -->` do not invalidate approval.
- On `work` hosts or confidential projects: place the plan in a local/gitignored Markdown file.

Fill all four required sections with concrete, non-placeholder content:

1. **Hypothesis**: one falsifiable claim ("If X, then Y measured by Z").
2. **Falsification**: concrete thresholds/outcomes that reject the hypothesis.
3. **Design & Controls**: baseline, changed variable(s), fixed hyperparameters, evaluation metric/split, resources/parallelism, and abort criteria.
4. **Preflight**: short pilot (<= 30 min) command and observed results (loss/metric trend, eval execution, throughput, checkpoint save/resume).

## 2. De-risk with a short pilot (<= 30 min)

Run a single-job pilot before full review when the backend supports bounded smoke runs:

- Bare server: `exp-gate run --smoke --minutes 15 -- <command...>` (kills the whole process group on timeout).
- PBS / Slurm: `exp-gate submit pbs|slurm --smoke --minutes 15 --script <script> -- [script-args...]` (forces <= 30m single-job walltime; rejects arrays and conflicting time options).
- Remote Colab VMs do not enforce local timeouts; verify locally first and gate Colab VM execution with an approved manifest.

Record concrete pilot observations in the Plan's `Preflight` section.

## 3. Commit code and prepare the pinned manifest

Commit tracked code and job scripts (`exp-gate` refuses dirty tracked trees on `HEAD`), then pin every execution input into `manifest.json`:

```bash
exp-gate prepare \
  --id <exp-id> \
  --backend <local|pbs|slurm|colab|remote> \
  --plan <path/to/plan.md> [--plan-id <id>] \
  --output <path/to/manifest.json> \
  --estimated-minutes <N> [--parallelism <K>] [--target-host <host>] \
  [--script <job.sh>] \
  [--scheduler-args "-q rt_HF -l walltime=03:00:00"] \
  [--env KEY=VAL ...] \
  [--input <untracked-config-or-design_matrix.csv> ...] \
  [--input-ref dataset=<ver> --input-ref ckpt=<id> ...] \
  [-- <command-or-script-args...>]
```

Pin everything that changes the computation: CLI args, compute-affecting env vars (`CONFIG`, etc.), untracked/gitignored configs, DoE `design_matrix.csv`, and dataset/checkpoint references.

## 4. Run cross-model review

Choose a reviewer from a different model family using `cross-model-review` section 1 (never the author's own family). Start `delegate_task` (`role: "review"`, `isolation: "worktree"` for committed code) and instruct the reviewer to follow `evidence-oriented-code-review` plus these four experiment-specific checks:

1. **Hypothesis & falsifiability**: Is the claim clear, falsifiable, and worth the compute cost? Will the planned measurements actually distinguish the hypothesis from alternatives?
2. **Experimental design & confounding**: Are baselines/controls comparable? Are multiple variables changing at once, or is there data leakage, metric mismatch, or missing seed/variance justification? For large sweeps/DoE matrices, confirm a single leading run gates full fan-out.
3. **Manifest-to-code fidelity**: Inspect the pinned `manifest.json`, `rev`, job script, CLI flags, `env`, `inputs`, and `scheduler_args` against the actual codebase. Look for flag typos, silent default fallbacks, wrong checkpoint/dataset paths, walltime/memory mismatches, or output directory overwrites.
4. **Pilot evidence**: Confirm the reported pilot actually exercised the critical path (forward/backward/eval/checkpoint save & resume) rather than a trivial no-op.

Handle findings per `cross-model-review` section 4. If you fix code, scripts, inputs, or the Plan block, re-commit, re-run `exp-gate prepare`, and re-review any behavioral or design changes.

## 5. Record portable approval and launch

Once the review outcome is `no_blocking_findings`:

```bash
exp-gate approve \
  --manifest <path/to/manifest.json> \
  --approval <path/to/approval.json> \
  --plan <path/to/plan.md> [--plan-id <id>] \
  --author-model <author-model> \
  --reviewer-model <reviewer-model> \
  --review-thread "<thread-link>" \
  --outcome no_blocking_findings \
  --pilot-summary "<concise observed pilot result>"
```

If launching on another host, copy `manifest.json` and `approval.json` via the channel permitted for that project (e.g. explicitly into `~/vaults/homelab/exp/<project>/` on `personal`/`lab` hosts when allowed, or alongside the job on `work` hosts). If the remote host does not share the repo or vault copy of the Plan file, copy the Plan file as well and pass `--plan`.

Launch through `exp-gate` (live plan verification is required for `verify`, `run`, and `submit`; plans inside the repo or `~/vaults/homelab` are resolved automatically via `plan.ref`, otherwise pass `--plan`):

- PBS / Slurm: `exp-gate submit pbs|slurm --manifest <m.json> --approval <a.json> [--plan <plan.md>]`
- Bare server / Colab runner: `exp-gate run --manifest <m.json> --approval <a.json> [--plan <plan.md>]`
- Project-specific remote runners (e.g. `//projects/gn100/exp`): verify first with `exp-gate verify --manifest <m.json> --approval <a.json> [--plan <plan.md>] [--rev <sha>]`
