"""The GitHub workflows: a release runs the same checks as CI (lint, tests, images) before it publishes, every action
is pinned to a commit, every token has the least it needs, and the release files carry their licences, checksums
and provenance."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
NAMES = ("ci.yml", "test.yml", "build.yml", "release.yml", "coverage.yml")


def text(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def job(workflow: str, name: str) -> str:
    """The lines of one job (from `  name:` to the next job)."""
    m = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text(workflow), re.M | re.S)
    assert m, f"no job {name} in {workflow}"
    return m.group(1)


def jobs(workflow: str) -> list[str]:
    body = text(workflow).split("\njobs:\n", 1)[1]
    return re.findall(r"^  ([\w-]+):\n", body, re.M)


def test_the_checks_are_one_reusable_workflow():
    t = text("test.yml")
    assert "workflow_call:" in t
    for check in ("uv run ruff check .", "uv run ruff format --check .", "uv run pytest", "scripts/screenshots.py"):
        assert check in t, check
    assert "git diff --exit-code -- docs/images" in t
    assert "git status --porcelain --untracked-files=all -- docs/images" in t  # a new picture counts too


def test_ci_runs_the_checks_and_the_build():
    assert "uses: ./.github/workflows/test.yml" in job("ci.yml", "test")
    assert "coverage-comment: true" in job("ci.yml", "test")
    assert "uses: ./.github/workflows/build.yml" in job("ci.yml", "build")


def test_a_release_publishes_only_after_the_checks_and_the_build():
    assert "uses: ./.github/workflows/test.yml" in job("release.yml", "test")
    assert "tag: ${{ github.ref_name }}" in job("release.yml", "build")  # the packages check the tag
    needs = re.search(r"needs:\s*\[([^\]]*)\]", job("release.yml", "publish"))
    assert needs and {n.strip() for n in needs.group(1).split(",")} == {"test", "build"}


def test_the_build_tests_every_binary_it_makes():
    binaries = job("build.yml", "binaries")
    steps = [
        "uv run pyinstaller --noconfirm main.spec",
        "uv run python scripts/exe_smoke.py",
        "uv run pyinstaller --noconfirm cli.spec",
        "uv run python scripts/cli_smoke.py",
        "scripts/licenses.py",
        "scripts/package.py cli",
    ]
    at = [binaries.index(step) for step in steps]
    assert at == sorted(at), "build, smoke test, licences, package: in this order"
    assert binaries.count("if: matrix.plugin") == 2  # the plugin only where Stream Dock runs
    for os_, platform in (("windows-latest", "windows-x86_64"), ("macos-latest", "macos-arm64")):
        assert f"os: {os_}\n            platform: {platform}\n            plugin: true" in binaries
    assert "os: ubuntu-latest\n            platform: linux-x86_64\n            plugin: false" in binaries


def test_the_build_writes_and_ships_the_full_licence_texts():
    build = text("build.yml")
    assert "scripts/licenses.py" in build
    assert (
        job("build.yml", "binaries").count("--licenses") == 1 and job("build.yml", "package").count("--licenses") == 2
    )
    assert "THIRD_PARTY_LICENSES-*.txt" in build and "--require-all" in job("build.yml", "package")


def test_every_release_file_is_checksummed_attested_and_verified_before_publishing():
    package, publish = job("build.yml", "package"), job("release.yml", "publish")
    files = ("com.unotakashi.systemmonitor.sdPlugin.zip", "system-monitor-*.zip", "system-monitor-*.tar.gz")
    checksums = re.search(r"sha256sum (.*) > SHA256SUMS\.txt", package)
    assert checksums and checksums.group(1).split() == list(files)
    for f in files:
        assert f"dist/{f}" in package and f"dist/{f}" in publish.split("attest-build-provenance")[1], f
    assert "dist/SHA256SUMS.txt" in package
    assert publish.index("sha256sum -c SHA256SUMS.txt") < publish.index("gh release create")
    assert "--verify-tag" in publish and "CHANGELOG.md" in publish


@pytest.mark.parametrize("name", NAMES)
def test_every_action_is_pinned_to_a_commit(name):
    uses = re.findall(r"uses: (\S+)(.*)", text(name))
    assert uses
    for target, rest in uses:
        if target.startswith("./"):
            continue  # this repository's own reusable workflows
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", target), target
        assert re.fullmatch(r"\s+# v\d+(\.\d+)*", rest), f"{target}: the version in a comment"


def test_the_same_action_is_pinned_to_the_same_commit_everywhere():
    pins: dict[str, set[str]] = {}
    for name in NAMES:
        for action, sha, version in re.findall(r"uses: ([\w.-]+/[\w./-]+)@([0-9a-f]{40})\s+# (v\S+)", text(name)):
            pins.setdefault(action, set()).add(f"{sha} {version}")
    assert pins and all(len(p) == 1 for p in pins.values()), pins


@pytest.mark.parametrize("name", NAMES)
def test_least_privilege(name):
    t = text(name)
    if name != "test.yml":  # a called workflow gets the caller's job permissions
        assert re.search(r"^permissions: \{\}$", t, re.M), "no token rights by default"
        for j in jobs(name):
            assert "permissions:" in job(name, j), f"{name}: job {j} states its permissions"
    assert "pull_request_target" not in t
    assert "write-all" not in t and "read-all" not in t
    for checkout in re.findall(r"uses: actions/checkout@.*\n(?:\s+with:\n(?:\s{10,}.*\n)*)?", t):
        assert "persist-credentials: false" in checkout, f"{name}: checkout keeps no token"


def test_only_the_publish_job_may_write_releases():
    writers = [(n, j) for n in NAMES for j in jobs(n) if "contents: write" in job(n, j)]
    assert sorted(writers) == [("ci.yml", "test"), ("release.yml", "publish")]  # ci: the coverage badge branch
    assert "id-token: write" in job("release.yml", "publish") and "attestations: write" in job("release.yml", "publish")
