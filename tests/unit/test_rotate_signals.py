"""Tests für scripts/rotate_signals.sh (Aufräumen des Signal-Ordners)."""

import os
import pathlib
import shutil
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).parents[2] / "scripts" / "rotate_signals.sh"
BASH = shutil.which("bash")


def _has_gnu_tools() -> bool:
    """Das Skript braucht bash mit GNU find (-printf) und sort/tail/cut (-z)."""
    if BASH is None:
        return False
    probe = (
        "find . -maxdepth 0 -printf x >/dev/null && sort -z </dev/null"
        " && tail -z -n 1 </dev/null && cut -z -f1 </dev/null"
    )
    try:
        result = subprocess.run([BASH, "-c", probe], capture_output=True, check=False)
        return result.returncode == 0
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _has_gnu_tools(), reason="braucht bash mit GNU find/sort/tail/cut"
)

BASE_TIME = 1_700_000_000


def _make_signals(folder: pathlib.Path, prefix: str, count: int, offset: int = 0):
    """Legt count Signale an; Signal i ist i Minuten jünger als Signal 0."""
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        file = folder / f"{prefix}2026-01-01-00-{i:02d}-00.txt"
        file.write_text("Started\n")
        mtime = BASE_TIME + (offset + i) * 60
        os.utime(file, (mtime, mtime))


def _names(folder: pathlib.Path, prefix: str) -> list[str]:
    return sorted(p.name for p in folder.glob(f"{prefix}*.txt"))


def _expected(prefix: str, newest: int, count: int = 10) -> list[str]:
    """Die count jüngsten der von _make_signals angelegten Namen."""
    return [
        f"{prefix}2026-01-01-00-{i:02d}-00.txt" for i in range(newest - count, newest)
    ]


def _rotate(folder: pathlib.Path, **env) -> subprocess.CompletedProcess:
    return subprocess.run(
        [BASH, str(SCRIPT), str(folder)],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=True,
    )


def test_keeps_latest_ten_of_each_kind(tmp_path):
    _make_signals(tmp_path, "Finished_pipeline_", 13)
    _make_signals(tmp_path, "Finished_fastview_", 12)
    _make_signals(tmp_path / "done", "Start_pipeline_", 15)
    _make_signals(tmp_path / "done", "Start_fastview_", 11)
    _make_signals(tmp_path / "failed", "Failed_fastview_", 14)

    _rotate(tmp_path)

    assert _names(tmp_path, "Finished_pipeline_") == _expected("Finished_pipeline_", 13)
    assert _names(tmp_path, "Finished_fastview_") == _expected("Finished_fastview_", 12)
    done = tmp_path / "done"
    assert _names(done, "Start_pipeline_") == _expected("Start_pipeline_", 15)
    assert _names(done, "Start_fastview_") == _expected("Start_fastview_", 11)
    failed = tmp_path / "failed"
    assert _names(failed, "Failed_fastview_") == _expected("Failed_fastview_", 14)


def test_newest_by_modification_time_not_name(tmp_path):
    # Beide Namensschemata gemischt: nach Name sortiert lägen die Bindestrich-Namen
    # immer "unten". Massgebend ist die Änderungszeit.
    done = tmp_path / "done"
    done.mkdir()
    for i in range(6):
        for name in (
            f"Start_fastview_2026-12-0{i + 1}-10-00-00.txt",
            f"Start_fastview_202612{i + 1:02d}T110000.txt",
        ):
            file = done / name
            file.write_text("Started\n")
            mtime = BASE_TIME + i * 86400 + (3600 if "T" in name else 0)
            os.utime(file, (mtime, mtime))

    _rotate(tmp_path)

    # 12 Dateien, die zwei ältesten (Tag 1) fallen weg
    assert _names(done, "Start_fastview_") == sorted(
        [f"Start_fastview_2026-12-0{d}-10-00-00.txt" for d in range(2, 7)]
        + [f"Start_fastview_202612{d:02d}T110000.txt" for d in range(2, 7)]
    )


def test_moves_failed_signals_to_failed_folder(tmp_path):
    _make_signals(tmp_path, "Failed_fastview_", 3)
    _make_signals(tmp_path / "failed", "Failed_fastview_", 10, offset=-100)

    _rotate(tmp_path)

    assert _names(tmp_path, "Failed_fastview_") == []
    failed = _names(tmp_path / "failed", "Failed_fastview_")
    assert len(failed) == 10
    # Die drei verschobenen Signale sind die jüngsten und bleiben erhalten.
    assert set(_expected("Failed_fastview_", 3, 3)) <= set(failed)


def test_leaves_open_signals_and_other_files_alone(tmp_path):
    _make_signals(tmp_path, "Start_pipeline_", 12)
    _make_signals(tmp_path, "Start_fastview_", 12)
    _make_signals(tmp_path, "Running_pipeline_", 1)
    _make_signals(tmp_path, "Running_fastview_", 1)
    (tmp_path / "run_pipeline.lock").write_text("123\n")
    (tmp_path / "pipeline_start.bat").write_text("@echo off\n")

    _rotate(tmp_path)

    assert len(_names(tmp_path, "Start_pipeline_")) == 12
    assert len(_names(tmp_path, "Start_fastview_")) == 12
    assert len(_names(tmp_path, "Running_")) == 2
    assert (tmp_path / "run_pipeline.lock").exists()
    assert (tmp_path / "pipeline_start.bat").exists()


def test_fewer_than_ten_are_kept(tmp_path):
    _make_signals(tmp_path, "Finished_pipeline_", 4)

    _rotate(tmp_path)

    assert len(_names(tmp_path, "Finished_pipeline_")) == 4
    assert (tmp_path / "failed").is_dir()


def test_keep_count_configurable(tmp_path):
    _make_signals(tmp_path / "done", "Start_pipeline_", 6)

    _rotate(tmp_path, KEEP_SIGNALS="2")

    assert _names(tmp_path / "done", "Start_pipeline_") == _expected(
        "Start_pipeline_", 6, 2
    )


def test_missing_signal_folder_is_no_error(tmp_path):
    _rotate(tmp_path / "does-not-exist")
