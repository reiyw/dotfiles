#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = [
#   "pydantic>=2.10,<3",
#   "pytest>=8,<10",
#   "pyyaml>=6.0,<7",
# ]
# ///
"""Unit and integration tests for dot_local/bin/executable_exp-gate."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
EXP_GATE_PATH = REPO_ROOT / "dot_local" / "bin" / "executable_exp-gate"


def load_exp_gate():
    loader = importlib.machinery.SourceFileLoader("exp_gate", str(EXP_GATE_PATH))
    spec = importlib.util.spec_from_loader("exp_gate", loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["exp_gate"] = mod
    spec.loader.exec_module(mod)
    return mod


EG = load_exp_gate()

VALID_PLAN_BODY = """\
## Hypothesis
- Adding 5% cosine warmup removes loss spikes after 10k steps and reduces val PPL below 12.4.

## Falsification
- Reject if any loss spike (> 2x running mean) occurs before 10k steps or val PPL >= 12.4.

## Design & Controls
- Baseline: run 0041 (val PPL 12.4, warmup=0).
- Changed variable: warmup_ratio=0.05 only; all other hyperparameters and seed fixed.

## Preflight
- Ran 50-step smoke test on 1 GPU: loss 4.21 -> 3.18, eval pipeline and ckpt save/resume verified.
"""


def write_executable(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def init_git_repo(repo: Path) -> str:
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "train.py").write_text("print('train v1')\n", encoding="utf-8")
    write_executable(
        repo / "job.sh",
        "#!/usr/bin/env bash\n#PBS -l walltime=00:20:00\necho running\n",
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()


def find_uv_dir() -> str:
    uv_bin = shutil.which("uv")
    if uv_bin:
        # Do not call .resolve(): aqua installs `uv` as a symlink to `aqua-proxy`
        # in another directory that does not itself contain a `uv` entry.
        return str(Path(uv_bin).parent)
    aqua_bin = Path.home() / ".local" / "share" / "aquaproj-aqua" / "bin"
    if (aqua_bin / "uv").exists():
        return str(aqua_bin)
    pytest.fail("uv executable is required to test exp-gate shebang execution")


class GateHarness:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.real_home = Path.home()
        self.home = root / "home"
        self.home.mkdir()
        self.repo = root / "repo"
        self.repo.mkdir()
        self.head = init_git_repo(self.repo)
        self.state_dir = root / "state"
        self.wrapper_bin = root / "wrapper_bin"
        self.fake_bin = root / "fake_bin"
        self.fake_bin.mkdir()
        self.plan = self.home / "vaults" / "homelab" / "exp" / "demo" / "journal.md"
        self.plan.parent.mkdir(parents=True, exist_ok=True)
        self.plan.write_text(
            "<!-- exp-gate:begin e1 -->\n" + VALID_PLAN_BODY + "<!-- exp-gate:end e1 -->\n",
            encoding="utf-8",
        )
        self.manifest = root / "manifest.json"
        self.approval = root / "approval.json"
        self.log_file = root / "invocations.jsonl"
        self.uv_dir = find_uv_dir()

    def base_env(self) -> dict[str, str]:
        env = os.environ.copy()
        # Preserve uv and aqua caches when isolating HOME per test.
        env.setdefault("UV_CACHE_DIR", str(self.real_home / ".cache" / "uv"))
        env.setdefault("UV_PYTHON_INSTALL_DIR", str(self.real_home / ".local" / "share" / "uv" / "python"))
        env.setdefault("AQUA_ROOT_DIR", str(self.real_home / ".local" / "share" / "aquaproj-aqua"))
        env.setdefault("AQUA_GLOBAL_CONFIG", str(self.real_home / "aqua.yaml"))
        env["HOME"] = str(self.home)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env[EG.STATE_DIR_ENV] = str(self.state_dir)
        env[EG.WRAPPER_BIN_ENV] = str(self.wrapper_bin)
        py_dir = str(Path(sys.executable).resolve().parent)
        path_parts = [
            str(self.wrapper_bin),
            str(self.fake_bin),
            self.uv_dir,
            py_dir,
            "/usr/bin",
            "/bin",
        ]
        env["PATH"] = os.pathsep.join(dict.fromkeys(path_parts))
        env["TEST_LOG_FILE"] = str(self.log_file)
        env.pop(EG.SESSION_ENV, None)
        return env

    def run_cli(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        via_shebang: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [str(EXP_GATE_PATH), *args] if via_shebang else [sys.executable, str(EXP_GATE_PATH), *args]
        return subprocess.run(
            cmd,
            cwd=str(cwd or self.repo),
            env=env or self.base_env(),
            capture_output=True,
            text=True,
            check=False,
        )

    def install_fake_tool(self, name: str, *, directory: Path | None = None, tag: str | None = None) -> Path:
        target_dir = directory or self.fake_bin
        label = tag or name
        script = f"""#!/usr/bin/env python3
import json, os, sys
rec = {{
    "tool": {label!r},
    "cwd": os.getcwd(),
    "argv": sys.argv[1:],
    "env": {{
        k: os.environ.get(k)
        for k in ("CONFIG", "SBATCH_TIMELIMIT", "SLURM_TIMELIMIT", "SBATCH_ARRAY_INX", "SBATCH_ACCOUNT", "PBS_DPREFIX", "EXP_GATE_SESSION")
        if k in os.environ
    }},
}}
with open(os.environ["TEST_LOG_FILE"], "a", encoding="utf-8") as fp:
    fp.write(json.dumps(rec) + "\\n")
print(f"FAKE-{label}: ok")
"""
        return write_executable(target_dir / name, script)

    def prepare_and_approve(
        self,
        *,
        backend: str,
        script: str | None = "job.sh",
        plan_path: Path | None = None,
        extra_prepare: list[str] | None = None,
        author_model: str = "gemini-4-neon",
        reviewer_model: str = "gpt-6.2-sol",
    ) -> None:
        use_plan = plan_path or self.plan
        prep_args = [
            "prepare",
            "--id",
            "e1",
            "--backend",
            backend,
            "--plan",
            str(use_plan),
            "--output",
            str(self.manifest),
            "--estimated-minutes",
            "120",
        ]
        if script:
            prep_args.extend(["--script", script])
        if extra_prepare:
            prep_args.extend(extra_prepare)
        r = self.run_cli(prep_args)
        assert r.returncode == 0, r.stderr

        r = self.run_cli(
            [
                "approve",
                "--manifest",
                str(self.manifest),
                "--approval",
                str(self.approval),
                "--plan",
                str(use_plan),
                "--author-model",
                author_model,
                "--reviewer-model",
                reviewer_model,
                "--review-thread",
                "t3-thread://demo",
                "--outcome",
                "no_blocking_findings",
                "--pilot-summary",
                "50-step pilot passed",
            ]
        )
        assert r.returncode == 0, r.stderr

    def last_logged(self) -> dict:
        return json.loads(self.log_file.read_text(encoding="utf-8").splitlines()[-1])


@pytest.fixture
def harness(tmp_path: Path) -> GateHarness:
    return GateHarness(tmp_path)


# ---------------------------------------------------------------------------
# Unit tests: plan parsing, YAML frontmatter, model families, durations, colab
# ---------------------------------------------------------------------------


def test_bounded_block_ignores_frontmatter_and_appended_logs(tmp_path: Path) -> None:
    p = tmp_path / "journal.md"
    p.write_text(
        "---\nproject: demo\nstatus: active\n---\n\n"
        "<!-- exp-gate:begin run1 -->\n"
        + VALID_PLAN_BODY
        + "<!-- exp-gate:end run1 -->\n\n"
        "## Journal\n- [HUNCH] initial note\n",
        encoding="utf-8",
    )
    pid1, text1, sha1 = EG.extract_plan_block(p)
    assert pid1 == "run1"
    assert EG.validate_plan_text(text1) == []

    p.write_text(
        "---\nproject: demo\nstatus: done\n---\n\n"
        "<!-- exp-gate:begin run1 -->\n"
        + VALID_PLAN_BODY
        + "<!-- exp-gate:end run1 -->\n\n"
        "## Journal\n- [HUNCH] initial note\n- [RESOLVED] finished\n",
        encoding="utf-8",
    )
    _, _, sha2 = EG.extract_plan_block(p)
    assert sha1 == sha2

    p.write_text(
        "<!-- exp-gate:begin run1 -->\n"
        + VALID_PLAN_BODY.replace("12.4", "11.9")
        + "<!-- exp-gate:end run1 -->\n",
        encoding="utf-8",
    )
    _, _, sha3 = EG.extract_plan_block(p)
    assert sha1 != sha3


def test_yaml_frontmatter_multiline_and_lists() -> None:
    plan = """\
---
hypothesis: |
  Cosine warmup 5% eliminates late-stage loss spikes.
falsification:
  - val PPL >= 12.4
  - any spike > 2x running mean
design:
  baseline: run 0041
  changed: warmup_ratio=0.05
preflight: "50-step smoke run verified loss drop and checkpoint resume"
---
"""
    assert EG.validate_plan_text(plan) == []

    malformed = "---\nhypothesis: [unclosed\n---\n"
    with pytest.raises(EG.GateError, match="invalid YAML frontmatter"):
        EG.validate_plan_text(malformed)


def test_multiple_blocks_and_marker_errors(tmp_path: Path) -> None:
    p = tmp_path / "journal.md"
    p.write_text(
        "<!-- exp-gate:begin a -->\n"
        + VALID_PLAN_BODY
        + "<!-- exp-gate:end a -->\n"
        "<!-- exp-gate:begin b -->\n"
        + VALID_PLAN_BODY.replace("5%", "10%")
        + "<!-- exp-gate:end b -->\n",
        encoding="utf-8",
    )
    with pytest.raises(EG.GateError, match="multiple exp-gate blocks"):
        EG.extract_plan_block(p)
    pid, _, _ = EG.extract_plan_block(p, "b")
    assert pid == "b"

    unclosed = tmp_path / "unclosed.md"
    unclosed.write_text("<!-- exp-gate:begin x -->\n" + VALID_PLAN_BODY, encoding="utf-8")
    with pytest.raises(EG.GateError, match="unclosed"):
        EG.extract_plan_block(unclosed)

    mismatched = tmp_path / "mismatched.md"
    mismatched.write_text(
        "<!-- exp-gate:begin x -->\n" + VALID_PLAN_BODY + "<!-- exp-gate:end y -->\n",
        encoding="utf-8",
    )
    with pytest.raises(EG.GateError, match="does not match"):
        EG.extract_plan_block(mismatched)


def test_rejects_placeholders_and_accepts_japanese_headings() -> None:
    bad = "## Hypothesis\nTBD\n## Falsification\n<fill>\n## Design\n- baseline\n## Preflight\n- ok\n"
    assert EG.validate_plan_text(bad) == ["hypothesis", "falsification"]

    jp = (
        "## 仮説\n- 学習率を下げると安定する\n"
        "## 棄却条件\n- 発散またはval loss悪化\n"
        "## 実験設計\n- baselineとの1要因比較\n"
        "## パイロット\n- 10ステップ実行し異常なし\n"
    )
    assert EG.validate_plan_text(jp) == []


def test_distinct_and_same_model_families() -> None:
    assert EG.check_distinct_families("claude-opus-5-5", "gpt-6.2-sol") == ("claude", "gpt")
    assert EG.check_distinct_families("human", "gemini-4-neon") == ("human", "gemini")

    with pytest.raises(EG.GateError):
        EG.check_distinct_families("gpt-6.2-sol", "gpt-6.3-astra")
    with pytest.raises(EG.GateError):
        EG.check_distinct_families("gemini-4-neon", "gemini-4-carbon")
    with pytest.raises(EG.GateError):
        EG.check_distinct_families("claude-opus-5-5", "human")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("00:30:00", 1800),
        ("15:00", 900),
        ("1-00:00:00", 86400),
        ("30", 1800),
        ("0", None),
        ("00:00:00", None),
        ("UNLIMITED", None),
        ("INFINITE", None),
    ],
)
def test_slurm_and_pbs_durations(raw: str, expected: int | None) -> None:
    assert EG.parse_duration_seconds(raw) == expected


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["--auth=oauth2", "--config", "/tmp/c.json", "whoami"], ("whoami", False)),
        (["--client-oauth-config", "./oauth.json", "stop", "--all"], ("stop", False)),
        (["--public-api", "--client-oauth-config", "./oauth.json", "sessions"], ("sessions", False)),
        (["--auth", "adc", "new", "--gpu", "T4"], ("new", False)),
        (["new", "--help"], ("new", True)),
        (["exec", "vm1", "--", "python", "train.py", "--help"], ("exec", False)),
        (["--version"], (None, True)),
    ],
)
def test_colab_subcommand_parsing(argv: list[str], expected: tuple[str | None, bool]) -> None:
    assert EG.parse_colab_subcommand(argv) == expected


# ---------------------------------------------------------------------------
# End-to-end & regression tests (covering F1-F10)
# ---------------------------------------------------------------------------


def test_shebang_execution_and_unfilled_init_plan_rejected(harness: GateHarness) -> None:
    """F10 regression: unmodified `init-plan` output must be rejected by `prepare`."""
    r = harness.run_cli(["--help"], via_shebang=True)
    assert r.returncode == 0, r.stderr
    assert "Pre-experiment cross-model review gate" in r.stdout
    assert r.stderr == ""

    journal = harness.root / "new_journal.md"
    r1 = harness.run_cli(["init-plan", "exp_01", "-o", str(journal)], via_shebang=True)
    assert r1.returncode == 0, r1.stderr

    # Unmodified template must fail validation and prepare.
    _, text, _ = EG.extract_plan_block(journal)
    assert EG.validate_plan_text(text) == ["hypothesis", "falsification", "design", "preflight"]
    r_prep = harness.run_cli(
        [
            "prepare",
            "--id",
            "exp_01",
            "--backend",
            "local",
            "--plan",
            str(journal),
            "--output",
            str(harness.manifest),
            "--estimated-minutes",
            "60",
            "--",
            "python",
            "train.py",
        ]
    )
    assert r_prep.returncode == 2
    assert "missing substantive required sections" in r_prep.stderr

    # Refuses overwrite without --append; appends cleanly with --append.
    assert harness.run_cli(["init-plan", "exp_02", "-o", str(journal)]).returncode == 2
    assert harness.run_cli(["init-plan", "exp_02", "-o", str(journal), "--append"]).returncode == 0


def test_run_and_submit_execute_in_verified_repo_cwd(harness: GateHarness) -> None:
    """F1 regression: launching with --repo from another directory must use verified repo as cwd."""
    other_dir = harness.root / "other_checkout"
    other_dir.mkdir()
    (other_dir / "train.py").write_text("raise SystemExit('WRONG CHECKOUT')\n", encoding="utf-8")

    # Approved `run` from other_dir with --repo pointing at harness.repo must execute harness.repo/train.py.
    harness.prepare_and_approve(
        backend="local",
        script=None,
        extra_prepare=["--", sys.executable, "train.py"],
    )
    r = harness.run_cli(
        [
            "run",
            "--repo",
            str(harness.repo),
            "--manifest",
            str(harness.manifest),
            "--approval",
            str(harness.approval),
        ],
        cwd=other_dir,
    )
    assert r.returncode == 0, r.stderr
    assert "train v1" in r.stdout

    # Approved `submit pbs` from other_dir with --repo must invoke qsub with cwd == harness.repo.
    harness.install_fake_tool("qsub")
    harness.prepare_and_approve(
        backend="pbs",
        extra_prepare=["--scheduler-args", "-l walltime=02:00:00"],
    )
    r_sub = harness.run_cli(
        [
            "submit",
            "pbs",
            "--repo",
            str(harness.repo),
            "--manifest",
            str(harness.manifest),
            "--approval",
            str(harness.approval),
        ],
        cwd=other_dir,
    )
    assert r_sub.returncode == 0, r_sub.stderr
    assert Path(harness.last_logged()["cwd"]).resolve() == harness.repo.resolve()


def test_plan_edits_after_approval_detected_without_explicit_plan_flag(harness: GateHarness) -> None:
    """F4 regression: vault/repo plan.ref auto-verifies live; external plans require --plan."""
    harness.prepare_and_approve(
        backend="local",
        script=None,
        extra_prepare=["--", sys.executable, "train.py"],
    )
    mdata = json.loads(harness.manifest.read_text(encoding="utf-8"))
    assert mdata["plan"]["ref"] == "vault:exp/demo/journal.md"

    # Edit the vault journal block AFTER approval -> `run` without `--plan` must still fail!
    harness.plan.write_text(
        "<!-- exp-gate:begin e1 -->\n"
        + VALID_PLAN_BODY.replace("12.4", "10.0")
        + "<!-- exp-gate:end e1 -->\n",
        encoding="utf-8",
    )
    r = harness.run_cli(["run", "--manifest", str(harness.manifest), "--approval", str(harness.approval)])
    assert r.returncode == 2
    assert "plan block changed" in r.stderr

    # External plan (outside repo & vault) has plan.ref == None -> omitting --plan on run must fail!
    ext_plan = harness.root / "external_plan.md"
    ext_plan.write_text("<!-- exp-gate:begin e1 -->\n" + VALID_PLAN_BODY + "<!-- exp-gate:end e1 -->\n", encoding="utf-8")
    harness.prepare_and_approve(
        backend="local",
        script=None,
        plan_path=ext_plan,
        extra_prepare=["--", sys.executable, "train.py"],
    )
    r_no_plan = harness.run_cli(["run", "--manifest", str(harness.manifest), "--approval", str(harness.approval)])
    assert r_no_plan.returncode == 2
    assert "live plan verification is required" in r_no_plan.stderr

    r_with_plan = harness.run_cli(
        ["run", "--manifest", str(harness.manifest), "--approval", str(harness.approval), "--plan", str(ext_plan)]
    )
    assert r_with_plan.returncode == 0, r_with_plan.stderr

    # F12: `verify` also requires live plan verification when plan.ref is absent or missing on host!
    r_ver_no_plan = harness.run_cli(["verify", "--manifest", str(harness.manifest), "--approval", str(harness.approval)])
    assert r_ver_no_plan.returncode == 1
    assert "live plan verification is required" in r_ver_no_plan.stderr

    r_ver_with_plan = harness.run_cli(
        ["verify", "--manifest", str(harness.manifest), "--approval", str(harness.approval), "--plan", str(ext_plan)]
    )
    assert r_ver_with_plan.returncode == 0, r_ver_with_plan.stderr


def test_prepare_from_subdir_pins_workdir_for_run(harness: GateHarness) -> None:
    """F11 regression: preparing in repo/experiments/ must also launch run in repo/experiments/."""
    exp_dir = harness.repo / "experiments"
    exp_dir.mkdir()
    (exp_dir / "config.yaml").write_text("tag: subdir-ok\n", encoding="utf-8")
    (exp_dir / "run_sub.py").write_text(
        "from pathlib import Path\nprint(Path('config.yaml').read_text().strip())\n",
        encoding="utf-8",
    )
    # Put a decoy untracked config.yaml at repo root to prove root is NOT read.
    (harness.repo / "config.yaml").write_text("tag: WRONG-ROOT\n", encoding="utf-8")
    subprocess.run(["git", "add", "experiments/run_sub.py"], cwd=harness.repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add subdir runner"], cwd=harness.repo, check=True)

    r_prep = harness.run_cli(
        [
            "prepare",
            "--id",
            "sub1",
            "--backend",
            "local",
            "--plan",
            str(harness.plan),
            "--output",
            str(harness.manifest),
            "--estimated-minutes",
            "60",
            "--input",
            "config.yaml",
            "--",
            sys.executable,
            "run_sub.py",
        ],
        cwd=exp_dir,
    )
    assert r_prep.returncode == 0, r_prep.stderr
    mdata = json.loads(harness.manifest.read_text(encoding="utf-8"))
    assert mdata["execution"]["workdir"] == "experiments"
    assert mdata["execution"]["inputs"][0]["path"] == "experiments/config.yaml"

    r_app = harness.run_cli(
        [
            "approve",
            "--manifest",
            str(harness.manifest),
            "--approval",
            str(harness.approval),
            "--author-model",
            "gemini-4-neon",
            "--reviewer-model",
            "gpt-6.2-sol",
            "--review-thread",
            "t3-thread://demo",
            "--outcome",
            "no_blocking_findings",
            "--pilot-summary",
            "subdir pilot ok",
        ],
        cwd=harness.repo,
    )
    assert r_app.returncode == 0, r_app.stderr

    # Launch from repo root -> must still execute in repo/experiments and read experiments/config.yaml!
    r_run = harness.run_cli(
        ["run", "--manifest", str(harness.manifest), "--approval", str(harness.approval)],
        cwd=harness.repo,
    )
    assert r_run.returncode == 0, r_run.stderr
    assert "tag: subdir-ok" in r_run.stdout

    # F15: preparing from repo root with `--repo experiments --input config.yaml` must hash
    # experiments/config.yaml (not root config.yaml) so prepare and launch share the same base.
    r_prep_repo = harness.run_cli(
        [
            "prepare",
            "--id",
            "sub2",
            "--repo",
            "experiments",
            "--backend",
            "local",
            "--plan",
            str(harness.plan),
            "--output",
            str(harness.manifest),
            "--estimated-minutes",
            "60",
            "--input",
            "config.yaml",
            "--",
            sys.executable,
            "run_sub.py",
        ],
        cwd=harness.repo,
    )
    assert r_prep_repo.returncode == 0, r_prep_repo.stderr
    mdata2 = json.loads(harness.manifest.read_text(encoding="utf-8"))
    assert mdata2["execution"]["workdir"] == "experiments"
    assert mdata2["execution"]["inputs"][0]["path"] == "experiments/config.yaml"
    assert mdata2["execution"]["inputs"][0]["sha256"] == EG.sha256_file(exp_dir / "config.yaml")

    # F16: verify --rev <old-rev> succeeds even if `experiments/` is renamed on HEAD.
    subprocess.run(["git", "add", "experiments/config.yaml"], cwd=harness.repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "track subdir config"], cwd=harness.repo, check=True)
    old_rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=harness.repo, text=True).strip()
    r_p16 = harness.run_cli(
        [
            "prepare",
            "--id",
            "sub16",
            "--repo",
            "experiments",
            "--backend",
            "local",
            "--plan",
            str(harness.plan),
            "--output",
            str(harness.manifest),
            "--estimated-minutes",
            "60",
            "--input",
            "config.yaml",
            "--",
            sys.executable,
            "run_sub.py",
        ],
        cwd=harness.repo,
    )
    assert r_p16.returncode == 0, r_p16.stderr
    assert (
        harness.run_cli(
            [
                "approve",
                "--manifest",
                str(harness.manifest),
                "--approval",
                str(harness.approval),
                "--author-model",
                "gemini-4-neon",
                "--reviewer-model",
                "gpt-6.2-sol",
                "--review-thread",
                "t3-thread://demo",
                "--outcome",
                "no_blocking_findings",
                "--pilot-summary",
                "ok",
            ],
            cwd=harness.repo,
        ).returncode
        == 0
    )
    subprocess.run(["git", "mv", "experiments", "experiments_renamed"], cwd=harness.repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "rename experiments"], cwd=harness.repo, check=True)
    r_v16 = harness.run_cli(
        [
            "verify",
            "--manifest",
            str(harness.manifest),
            "--approval",
            str(harness.approval),
            "--rev",
            old_rev,
        ],
        cwd=harness.repo,
    )
    assert r_v16.returncode == 0, r_v16.stderr

    # F17: replacing an untracked workdir with a symlink after approval must fail verify/run!
    scratch = harness.repo / "scratch"
    scratch.mkdir()
    r_p17 = harness.run_cli(
        [
            "prepare",
            "--id",
            "sub17",
            "--repo",
            "scratch",
            "--backend",
            "local",
            "--plan",
            str(harness.plan),
            "--output",
            str(harness.manifest),
            "--estimated-minutes",
            "60",
            "--",
            sys.executable,
            "../train.py",
        ],
        cwd=harness.repo,
    )
    assert r_p17.returncode == 0, r_p17.stderr
    assert (
        harness.run_cli(
            [
                "approve",
                "--manifest",
                str(harness.manifest),
                "--approval",
                str(harness.approval),
                "--author-model",
                "gemini-4-neon",
                "--reviewer-model",
                "gpt-6.2-sol",
                "--review-thread",
                "t3-thread://demo",
                "--outcome",
                "no_blocking_findings",
                "--pilot-summary",
                "ok",
            ],
            cwd=harness.repo,
        ).returncode
        == 0
    )
    outside = harness.root / "outside_scratch"
    outside.mkdir()
    scratch.rmdir()
    scratch.symlink_to(outside)
    r_v17 = harness.run_cli(
        ["verify", "--manifest", str(harness.manifest), "--approval", str(harness.approval)],
        cwd=harness.repo,
    )
    assert r_v17.returncode == 1
    assert "symlink" in r_v17.stderr


def test_symlink_dotdot_and_non_head_tracked_symlink_rejected(harness: GateHarness) -> None:
    """F13 & F14 regressions: reject any symlink/.. traversal (even same-dir target) and tracked symlinks on non-HEAD --rev."""
    configs_dir = harness.repo / "configs"
    v1_dir = configs_dir / "v1"
    v1_dir.mkdir(parents=True)
    (configs_dir / "defaults.yaml").write_text("lr: 0.001\n", encoding="utf-8")
    (configs_dir / "config.yaml").write_text("lr: 0.001\n", encoding="utf-8")
    # F13 maintained case: current -> v1 resolves configs/current/../defaults.yaml to configs/defaults.yaml
    # at prepare time, yet must STILL be rejected because retargeting `current` later would shift `..`!
    (configs_dir / "current").symlink_to("v1")

    r_f13 = harness.run_cli(
        [
            "prepare",
            "--id",
            "f13",
            "--backend",
            "local",
            "--plan",
            str(harness.plan),
            "--output",
            str(harness.manifest),
            "--estimated-minutes",
            "60",
            "--input",
            "configs/current/../defaults.yaml",
            "--",
            sys.executable,
            "train.py",
        ]
    )
    assert r_f13.returncode == 2
    assert "traverses '..' across a symlink" in r_f13.stderr

    # F14: tracked symlink hashed from non-HEAD --rev must fail explicitly.
    tracked_link = harness.repo / "tracked_cfg.yaml"
    tracked_link.symlink_to("configs/config.yaml")
    subprocess.run(["git", "add", "configs/config.yaml", "tracked_cfg.yaml"], cwd=harness.repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add tracked symlink"], cwd=harness.repo, check=True)
    old_rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=harness.repo, text=True).strip()
    (harness.repo / "train.py").write_text("print('train v2')\n", encoding="utf-8")
    subprocess.run(["git", "add", "train.py"], cwd=harness.repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "move HEAD"], cwd=harness.repo, check=True)

    r_f14 = harness.run_cli(
        [
            "prepare",
            "--id",
            "f14",
            "--backend",
            "local",
            "--rev",
            old_rev,
            "--plan",
            str(harness.plan),
            "--output",
            str(harness.manifest),
            "--estimated-minutes",
            "60",
            "--input",
            "tracked_cfg.yaml",
            "--",
            sys.executable,
            "train.py",
        ]
    )
    assert r_f14.returncode == 2
    assert "tracked symlink" in r_f14.stderr


def test_input_symlink_retargeting_is_detected(harness: GateHarness) -> None:
    """F7 regression: --input symlink must record the symlink path, not its dereferenced target."""
    cfg_dir = harness.repo / "configs"
    cfg_dir.mkdir()
    a_yaml = cfg_dir / "a.yaml"
    b_yaml = cfg_dir / "b.yaml"
    a_yaml.write_text("lr: 0.001\n", encoding="utf-8")
    b_yaml.write_text("lr: 0.1\n", encoding="utf-8")
    current = cfg_dir / "current.yaml"
    current.symlink_to(a_yaml)

    harness.prepare_and_approve(
        backend="local",
        script=None,
        extra_prepare=["--input", str(current), "--", sys.executable, "train.py"],
    )
    mdata = json.loads(harness.manifest.read_text(encoding="utf-8"))
    assert mdata["execution"]["inputs"][0]["path"] == "configs/current.yaml"

    # Retarget symlink to b.yaml after approval -> verify must fail!
    current.unlink()
    current.symlink_to(b_yaml)
    r = harness.run_cli(["verify", "--manifest", str(harness.manifest), "--approval", str(harness.approval)])
    assert r.returncode == 1
    assert "configs/current.yaml" in r.stderr


def test_pydantic_schema_rejects_tampered_manifest_and_approval(harness: GateHarness) -> None:
    harness.prepare_and_approve(backend="pbs", extra_prepare=["--scheduler-args", "-l walltime=02:00:00"])

    bad_manifest = harness.root / "bad_manifest.json"
    data = json.loads(harness.manifest.read_text(encoding="utf-8"))
    data["unexpected_key"] = True
    bad_manifest.write_text(json.dumps(data), encoding="utf-8")
    r = harness.run_cli(["verify", "--manifest", str(bad_manifest), "--approval", str(harness.approval)])
    assert r.returncode == 2
    assert "invalid manifest" in r.stderr

    bad_approval = harness.root / "bad_approval.json"
    adata = json.loads(harness.approval.read_text(encoding="utf-8"))
    adata["outcome"] = "changes_requested"
    bad_approval.write_text(json.dumps(adata), encoding="utf-8")
    r = harness.run_cli(["verify", "--manifest", str(harness.manifest), "--approval", str(bad_approval)])
    assert r.returncode == 1
    assert "no_blocking_findings" in r.stderr


def test_verify_detects_input_script_plan_and_git_drift(harness: GateHarness) -> None:
    cfg = harness.repo / "local_config.yaml"
    cfg.write_text("lr: 0.001\n", encoding="utf-8")
    harness.prepare_and_approve(
        backend="pbs",
        extra_prepare=[
            "--env",
            "CONFIG=local_config.yaml",
            "--input",
            str(cfg),
            "--input-ref",
            "dataset=v2.1",
            "--scheduler-args",
            "-l walltime=02:00:00",
        ],
    )

    r = harness.run_cli(
        [
            "verify",
            "--manifest",
            str(harness.manifest),
            "--approval",
            str(harness.approval),
            "--plan",
            str(harness.plan),
            "--json",
        ]
    )
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["ok"] is True

    cfg.write_text("lr: 0.01\n", encoding="utf-8")
    r = harness.run_cli(["verify", "--manifest", str(harness.manifest), "--approval", str(harness.approval)])
    assert r.returncode == 1
    assert "input file" in r.stderr
    cfg.write_text("lr: 0.001\n", encoding="utf-8")

    (harness.repo / "train.py").write_text("print('train v2')\n", encoding="utf-8")
    r = harness.run_cli(["verify", "--manifest", str(harness.manifest), "--approval", str(harness.approval)])
    assert r.returncode == 1
    assert "dirty" in r.stderr

    subprocess.run(["git", "add", "train.py"], cwd=harness.repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v2"], cwd=harness.repo, check=True)
    assert harness.run_cli(["verify", "--manifest", str(harness.manifest), "--approval", str(harness.approval)]).returncode == 1
    r_old = harness.run_cli(
        [
            "verify",
            "--manifest",
            str(harness.manifest),
            "--approval",
            str(harness.approval),
            "--rev",
            harness.head,
        ]
    )
    assert r_old.returncode == 0, r_old.stderr


def test_abci_home_qsub_preferred_over_earlier_opt_pbs_bin(harness: GateHarness) -> None:
    """F6 regression: ~/.local/bin/qsub (ABCI LLM-jp wrapper) must beat /opt/pbs/bin on PATH."""
    opt_pbs = harness.root / "opt_pbs_bin"
    opt_pbs.mkdir()
    harness.install_fake_tool("qsub", directory=opt_pbs, tag="opt-pbs-qsub")
    home_local_bin = harness.home / ".local" / "bin"
    harness.install_fake_tool("qsub", directory=home_local_bin, tag="abci-home-qsub")

    env = harness.base_env()
    # Put opt_pbs BEFORE home_local_bin on PATH!
    env["PATH"] = f"{harness.wrapper_bin}:{opt_pbs}:{home_local_bin}:{env['PATH']}"
    r = harness.run_cli(["submit", "pbs", "--smoke", "--minutes", "20", "--", "job.sh"], env=env)
    assert r.returncode == 0, r.stderr
    assert harness.last_logged()["tool"] == "abci-home-qsub"


def test_pbs_wrapper_smoke_and_approved_submit(harness: GateHarness) -> None:
    harness.install_fake_tool("qsub")
    r = harness.run_cli(["install-wrappers", "--auto"], via_shebang=True)
    assert r.returncode == 0, r.stderr
    # F5: --auto installs wrappers for all supported tools so later-installed CLIs are gated.
    for tool in ("qsub", "sbatch", "colab"):
        assert (harness.wrapper_bin / tool).is_file()

    # Direct qsub (including -h hold+stdin and -V env export in PBS) is blocked; --help passes.
    for argv in (
        ["qsub", str(harness.repo / "job.sh")],
        ["qsub", "-h"],
        ["qsub", "-V", str(harness.repo / "job.sh")],
    ):
        direct = subprocess.run(
            argv, cwd=harness.repo, env=harness.base_env(), capture_output=True, text=True, check=False
        )
        assert direct.returncode == 2
        assert "direct `qsub` submission is blocked" in direct.stderr

    r_help = subprocess.run(
        ["qsub", "--help"], cwd=harness.repo, env=harness.base_env(), capture_output=True, text=True, check=False
    )
    assert r_help.returncode == 0

    assert (
        harness.run_cli(["submit", "pbs", "--smoke", "--", "-l", "select=1:walltime=02:00:00", "job.sh"]).returncode
        != 0
    )
    assert harness.run_cli(["submit", "pbs", "--smoke", "--", "-J", "1-10", "job.sh"]).returncode != 0

    env = harness.base_env()
    env["PBS_DPREFIX"] = "#MYPBS"
    r_over = harness.run_cli(["submit", "pbs", "--smoke", "--minutes", "15", "--", "job.sh"], env=env)
    assert r_over.returncode != 0
    assert "00:20:00" in r_over.stderr

    r = harness.run_cli(["submit", "pbs", "--smoke", "--minutes", "20", "--", "job.sh"], env=env)
    assert r.returncode == 0, r.stderr
    logged = harness.last_logged()
    assert logged["argv"][:2] == ["-l", "walltime=00:20:00"]
    assert "PBS_DPREFIX" not in logged["env"]

    harness.prepare_and_approve(
        backend="pbs",
        extra_prepare=["--env", "CONFIG=exp.yaml", "--scheduler-args", "-q rt_HF -l walltime=03:00:00"],
    )
    r = harness.run_cli(
        ["submit", "pbs", "--manifest", str(harness.manifest), "--approval", str(harness.approval)],
        env=env,
    )
    assert r.returncode == 0, r.stderr
    logged = harness.last_logged()
    assert logged["argv"][:4] == ["-q", "rt_HF", "-l", "walltime=03:00:00"]
    assert logged["env"]["CONFIG"] == "exp.yaml"
    assert "PBS_DPREFIX" not in logged["env"]


def test_slurm_smoke_and_approved_env_sanitization(harness: GateHarness) -> None:
    """F3 & F8 regressions: reject `#SBATCH -a1-4` in smoke and strip ambient SBATCH_* on approved submit."""
    harness.install_fake_tool("sbatch")
    harness.run_cli(["install-wrappers", "--auto"])

    for content, expected_err in (
        ("#!/usr/bin/env bash\n#SBATCH --time=0\necho hi\n", "unlimited"),
        ("#!/usr/bin/env bash\n#SBATCH -a1-4\necho hi\n", "array"),
        ("#!/usr/bin/env bash\n#SBATCH --array=1-4\necho hi\n", "array"),
        ("#!/usr/bin/env bash\n#SBATCH --time-min=60\necho hi\n", "exceeds"),
    ):
        s = harness.repo / "bad_slurm.sh"
        write_executable(s, content)
        r = harness.run_cli(["submit", "slurm", "--smoke", "--", str(s)])
        assert r.returncode != 0
        assert expected_err in r.stderr

    ok_script = harness.repo / "ok_slurm.sh"
    write_executable(ok_script, "#!/usr/bin/env bash\necho ok\n")
    subprocess.run(["git", "add", "ok_slurm.sh"], cwd=harness.repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add slurm script"], cwd=harness.repo, check=True)

    env = harness.base_env()
    env["SBATCH_TIMELIMIT"] = "24:00:00"
    env["SBATCH_ARRAY_INX"] = "1-20"
    env["SBATCH_ACCOUNT"] = "ambient-acct"
    r = harness.run_cli(
        ["submit", "slurm", "--smoke", "--minutes", "25", "--script", str(ok_script), "--", "--arg1"],
        env=env,
    )
    assert r.returncode == 0, r.stderr
    logged = harness.last_logged()
    assert logged["argv"][0] == "--time=00:25:00"
    assert "SBATCH_TIMELIMIT" not in logged["env"]
    assert "SBATCH_ARRAY_INX" not in logged["env"]

    # F8: approved submit strips ambient SBATCH_* unless explicitly pinned in manifest.execution.env!
    harness.prepare_and_approve(
        backend="slurm",
        script="ok_slurm.sh",
        extra_prepare=[
            "--env",
            "SBATCH_ACCOUNT=pinned-acct",
            "--scheduler-args",
            "--time=02:00:00",
        ],
    )
    r_app = harness.run_cli(
        ["submit", "slurm", "--manifest", str(harness.manifest), "--approval", str(harness.approval)],
        env=env,
    )
    assert r_app.returncode == 0, r_app.stderr
    logged = harness.last_logged()
    assert "SBATCH_ARRAY_INX" not in logged["env"]
    assert "SBATCH_TIMELIMIT" not in logged["env"]
    assert logged["env"]["SBATCH_ACCOUNT"] == "pinned-acct"


def test_colab_wrapper_client_oauth_stop_and_gated_exec(harness: GateHarness) -> None:
    """F9 regression: `colab --client-oauth-config ./oauth.json stop --all` must pass."""
    harness.install_fake_tool("colab")
    harness.run_cli(["install-wrappers", "--auto"])

    for argv in (
        ["colab", "--auth=oauth2", "--config", "/tmp/c.json", "whoami"],
        ["colab", "--client-oauth-config", "./oauth.json", "stop", "--all"],
        ["colab", "--public-api", "--client-oauth-config", "./oauth.json", "sessions"],
        ["colab", "new", "--help"],
    ):
        r = subprocess.run(
            argv, cwd=harness.repo, env=harness.base_env(), capture_output=True, text=True, check=False
        )
        assert r.returncode == 0, f"{argv}: {r.stderr}"

    for argv in (
        ["colab", "--auth=oauth2", "new", "--gpu", "T4"],
        ["colab", "--client-oauth-config", "./oauth.json", "exec", "vm1", "--", "python", "train.py", "--help"],
        ["colab", "run", "nb.ipynb"],
        ["colab", "ssh", "vm1"],
    ):
        r = subprocess.run(
            argv, cwd=harness.repo, env=harness.base_env(), capture_output=True, text=True, check=False
        )
        assert r.returncode == 2, f"expected block for {argv}"

    assert harness.run_cli(["run", "--smoke", "--minutes", "1", "--", "colab", "new", "--gpu", "T4"]).returncode == 2

    runner = harness.repo / "fake_datagen.py"
    runner.write_text(
        "import subprocess, sys\n"
        "r = subprocess.run(['colab', '--auth=oauth2', '--config', '/tmp/c.json', 'new', '--gpu', 'T4'], "
        "start_new_session=True, check=False)\n"
        "sys.exit(r.returncode)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "fake_datagen.py"], cwd=harness.repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add datagen"], cwd=harness.repo, check=True)

    harness.prepare_and_approve(
        backend="colab",
        script=None,
        extra_prepare=["--", sys.executable, "fake_datagen.py"],
    )
    r = harness.run_cli(["run", "--manifest", str(harness.manifest), "--approval", str(harness.approval)])
    assert r.returncode == 0, r.stderr
    assert list((harness.state_dir / "sessions").glob("*.json")) == []


def test_auto_install_covers_later_installed_cli_and_respects_remove(harness: GateHarness) -> None:
    """F5 regression: `--auto` installs wrappers upfront (returning 127 until installed), and `--remove` persists."""
    r = harness.run_cli(["install-wrappers", "--auto"], via_shebang=True)
    assert r.returncode == 0, r.stderr

    r_missing = subprocess.run(
        ["colab", "version"],
        cwd=harness.repo,
        env=harness.base_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_missing.returncode == 127
    assert "command not found" in r_missing.stderr

    # Installing colab AFTER `install-wrappers --auto` immediately enforces without re-running!
    harness.install_fake_tool("colab")
    assert (
        subprocess.run(
            ["colab", "version"], cwd=harness.repo, env=harness.base_env(), capture_output=True, text=True, check=False
        ).returncode
        == 0
    )
    assert (
        subprocess.run(
            ["colab", "new"], cwd=harness.repo, env=harness.base_env(), capture_output=True, text=True, check=False
        ).returncode
        == 2
    )

    # --remove disables wrapper and persists across subsequent --auto runs.
    assert harness.run_cli(["install-wrappers", "--remove", "colab"]).returncode == 0
    assert not (harness.wrapper_bin / "colab").exists()
    assert harness.run_cli(["install-wrappers", "--auto"]).returncode == 0
    assert not (harness.wrapper_bin / "colab").exists()


def test_local_smoke_kills_surviving_worker_when_launcher_exits_early_or_ignores_sigterm(
    tmp_path: Path,
) -> None:
    """F2 regression: workers in the smoke pgroup must be killed even if launcher exits early or dies on SIGTERM."""
    # Case A: launcher forks a SIGTERM-ignoring worker and exits immediately.
    pid_file_a = tmp_path / "worker_a.pid"
    worker_code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    cmd_a = [
        sys.executable,
        "-c",
        (
            "import subprocess, sys; "
            f"p = subprocess.Popen([sys.executable, '-c', {worker_code!r}]); "
            f"open({str(pid_file_a)!r}, 'w').write(str(p.pid))"
        ),
    ]
    rc_a = EG._run_with_pgroup_timeout(cmd_a, timeout_seconds=5, env=os.environ.copy(), grace_seconds=0.3)
    assert rc_a == 0
    worker_a_pid = int(pid_file_a.read_text(encoding="utf-8").strip())
    assert not EG._pid_alive(worker_a_pid)

    # Case B: timeout fires, launcher dies immediately on SIGTERM, worker ignores SIGTERM -> must escalate to SIGKILL!
    pid_file_b = tmp_path / "worker_b.pid"
    cmd_b = [
        sys.executable,
        "-c",
        (
            "import subprocess, sys, time; "
            f"p = subprocess.Popen([sys.executable, '-c', {worker_code!r}]); "
            f"open({str(pid_file_b)!r}, 'w').write(str(p.pid)); "
            "time.sleep(60)"
        ),
    ]
    rc_b = EG._run_with_pgroup_timeout(cmd_b, timeout_seconds=1, env=os.environ.copy(), grace_seconds=0.3)
    assert rc_b == 124
    worker_b_pid = int(pid_file_b.read_text(encoding="utf-8").strip())
    assert not EG._pid_alive(worker_b_pid)


if __name__ == "__main__":
    sys.exit(pytest.main(["-v", "-p", "no:cacheprovider", __file__, *sys.argv[1:]]))
