import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "seed-npm-globals"


def make_package(prefix: Path, package: str, version: str, bins: dict[str, str]) -> None:
    root = prefix / "lib" / "node_modules" / package
    root.mkdir(parents=True)
    (root / "package.json").write_text(f'{{"name": "{package}", "version": "{version}"}}')
    (prefix / "bin").mkdir(parents=True, exist_ok=True)
    for name, relative in bins.items():
        executable = root / relative
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.write_text(f"#!/bin/sh\necho {name} {version}\n")
        executable.chmod(0o755)
        (prefix / "bin" / name).symlink_to(f"../lib/node_modules/{package}/{relative}")


def seed(src: Path, dest: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(SCRIPT), str(src), str(dest)], capture_output=True, text=True, check=True)


def run_command(prefix: Path, name: str) -> str:
    return subprocess.run([str(prefix / "bin" / name)], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def image_prefix(tmp_path: Path) -> Path:
    src = tmp_path / "opt-npm-global"
    make_package(src, "@anthropic-ai/claude-code", "1.0.0", {"claude": "bin/claude.exe"})
    make_package(src, "@openai/codex", "1.0.0", {"codex": "bin/codex.js"})
    make_package(src, "plain", "1.0.0", {"plain": "cli.js"})
    return src


def test_copies_packages_and_links_commands_into_the_destination(image_prefix: Path, tmp_path: Path) -> None:
    dest = tmp_path / "npm-global"
    seed(image_prefix, dest)

    for name, package in [("claude", "@anthropic-ai/claude-code"), ("codex", "@openai/codex"), ("plain", "plain")]:
        link = dest / "bin" / name
        assert link.is_symlink()
        # The command must resolve inside the destination prefix: T3 Code derives the prefix to update from it.
        assert link.resolve().is_relative_to((dest / "lib" / "node_modules" / package).resolve())
        assert run_command(dest, name) == f"{name} 1.0.0"
    assert not (dest / ".seed-staging").exists()


def test_leaves_an_already_installed_package_alone(image_prefix: Path, tmp_path: Path) -> None:
    dest = tmp_path / "npm-global"
    make_package(dest, "@openai/codex", "2.0.0", {"codex": "bin/codex.js"})

    seed(image_prefix, dest)

    assert run_command(dest, "codex") == "codex 2.0.0"
    assert run_command(dest, "claude") == "claude 1.0.0"


def test_is_idempotent(image_prefix: Path, tmp_path: Path) -> None:
    dest = tmp_path / "npm-global"
    seed(image_prefix, dest)
    second = seed(image_prefix, dest)

    assert "copying" not in second.stdout
    assert run_command(dest, "claude") == "claude 1.0.0"


def test_restores_a_missing_command_link_for_an_installed_package(image_prefix: Path, tmp_path: Path) -> None:
    dest = tmp_path / "npm-global"
    seed(image_prefix, dest)
    (dest / "bin" / "claude").unlink()

    seed(image_prefix, dest)

    assert run_command(dest, "claude") == "claude 1.0.0"


def test_does_not_link_a_command_the_installed_version_no_longer_has(image_prefix: Path, tmp_path: Path) -> None:
    dest = tmp_path / "npm-global"
    make_package(dest, "@openai/codex", "2.0.0", {"codex2": "bin/other.js"})

    seed(image_prefix, dest)

    assert not os.path.lexists(dest / "bin" / "codex")
    assert run_command(dest, "codex2") == "codex2 2.0.0"


def test_discards_a_copy_left_by_an_interrupted_boot(image_prefix: Path, tmp_path: Path) -> None:
    dest = tmp_path / "npm-global"
    partial = dest / ".seed-staging" / "package"
    partial.mkdir(parents=True)
    (partial / "half-copied").write_text("")

    seed(image_prefix, dest)

    assert not (dest / ".seed-staging").exists()
    assert not (dest / "lib" / "node_modules" / "@anthropic-ai" / "claude-code" / "half-copied").exists()
    assert run_command(dest, "claude") == "claude 1.0.0"


def test_skips_links_that_do_not_point_into_a_package(image_prefix: Path, tmp_path: Path) -> None:
    (image_prefix / "bin" / "stray").symlink_to("/usr/bin/true")
    (image_prefix / "bin" / "escape").symlink_to("../lib/node_modules/../../../etc/passwd")
    dest = tmp_path / "npm-global"

    result = seed(image_prefix, dest)

    assert not os.path.lexists(dest / "bin" / "stray")
    assert not os.path.lexists(dest / "bin" / "escape")
    assert "skipping escape" in result.stderr
    assert "skipping stray" in result.stderr
    assert run_command(dest, "claude") == "claude 1.0.0"
