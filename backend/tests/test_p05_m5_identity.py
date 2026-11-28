import hashlib
import json
import os
import subprocess
import sys
import time

import pytest

from app.services import process_identity
from app.services.simulation_runner import RunnerStatus, SimulationRunState, SimulationRunner


def command_hash(*args):
    return hashlib.sha256(subprocess.list2cmdline(list(args)).encode("utf-8")).hexdigest()


def complete_identity(**overrides):
    identity = {
        "process_pid": 4242,
        "process_create_time": 133_000_000_000_000_000,
        "spawn_cmd_sha256": command_hash(sys.executable, "run.py", "--config", "config.json"),
        "process_exe": r"C:\Python\python.exe",
        "process_started_at": "2026-11-28T10:00:00+00:00",
        "launcher_pid": 1234,
        "process_platform": "win32",
    }
    identity.update(overrides)
    return identity


def test_capture_persists_all_identity_fields_after_spawn(monkeypatch, tmp_path):
    observed = {
        "process_create_time": 133_000_000_000_000_000,
        "process_exe": r"C:\Python\python.exe",
        "command_line": subprocess.list2cmdline([sys.executable, "run.py"]),
    }
    monkeypatch.setattr(process_identity, "inspect_process", lambda pid: observed)
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "_run_states", {})

    identity = process_identity.capture_process_identity(4242, [sys.executable, "run.py"])
    state = SimulationRunState(
        "sim-identity", runner_status=RunnerStatus.RUNNING, **identity
    )
    SimulationRunner._save_run_state(state)

    payload = json.loads((tmp_path / "sim-identity" / "run_state.json").read_text(encoding="utf-8"))
    for key, value in identity.items():
        assert payload[key] == value
    assert payload["process_started_at"].endswith("+00:00")


def test_start_persists_identity_only_after_successful_spawn(monkeypatch, tmp_path):
    sim_dir = tmp_path / "sim-start"
    sim_dir.mkdir()
    (sim_dir / "simulation_config.json").write_text(
        json.dumps({"time_config": {"total_simulation_hours": 1, "minutes_per_round": 30}}),
        encoding="utf-8",
    )
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "run_parallel_simulation.py").write_text("pass\n", encoding="utf-8")
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "SCRIPTS_DIR", str(scripts_dir))
    monkeypatch.setattr(SimulationRunner, "_run_states", {})
    monkeypatch.setattr(SimulationRunner, "_processes", {})
    monkeypatch.setattr(SimulationRunner, "_monitor_threads", {})
    monkeypatch.setattr(SimulationRunner, "_action_queues", {})
    monkeypatch.setattr(SimulationRunner, "_stdout_files", {})
    monkeypatch.setattr(SimulationRunner, "_stderr_files", {})
    monkeypatch.setattr(SimulationRunner, "_graph_memory_enabled", {})
    monkeypatch.setattr(SimulationRunner, "_sync_simulation_status", lambda *args, **kwargs: None)
    monkeypatch.setattr(SimulationRunner, "_monitor_simulation", classmethod(lambda cls, *args: None))
    monkeypatch.setattr(
        "app.services.simulation_runner.ZepGraphMemoryManager.get_updater",
        lambda *args: None,
    )

    class StartedProcess:
        pid = 4242

        def poll(self):
            return None

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: StartedProcess())
    identity = complete_identity()
    monkeypatch.setattr(
        process_identity,
        "capture_process_identity",
        lambda pid, command, allow_partial=False: identity,
    )

    state = SimulationRunner.start_simulation("sim-start", platform="parallel")

    payload = json.loads((sim_dir / "run_state.json").read_text(encoding="utf-8"))
    assert state.process_pid == 4242
    for key, value in identity.items():
        assert payload[key] == value


def test_capture_failure_keeps_pid_but_marks_identity_unknown(monkeypatch):
    def fail(_pid):
        raise process_identity.ProcessIdentityError("access denied")

    monkeypatch.setattr(process_identity, "inspect_process", fail)
    identity = process_identity.capture_process_identity(
        4242, [sys.executable, "run.py"], allow_partial=True
    )

    assert identity["process_pid"] == 4242
    assert identity["process_create_time"] is None
    assert identity["process_exe"] is None
    assert identity["process_started_at"] is None


def test_load_old_run_state_without_identity_is_compatible(monkeypatch, tmp_path):
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    sim_dir = tmp_path / "sim-old"
    sim_dir.mkdir()
    (sim_dir / "run_state.json").write_text(
        json.dumps({"simulation_id": "sim-old", "runner_status": "running", "process_pid": 4242}),
        encoding="utf-8",
    )

    state = SimulationRunner._load_run_state("sim-old")

    assert state.process_pid == 4242
    assert state.process_create_time is None
    assert state.spawn_cmd_sha256 is None
    assert state.process_exe is None
    assert state.process_started_at is None
    assert state.launcher_pid is None
    assert state.process_platform is None


def test_verify_accepts_matching_identity(monkeypatch):
    identity = complete_identity()
    observed = {
        "process_create_time": identity["process_create_time"],
        "process_exe": identity["process_exe"].lower(),
        "command_line": subprocess.list2cmdline(
            [sys.executable, "run.py", "--config", "config.json"]
        ),
    }
    monkeypatch.setattr(process_identity, "inspect_process", lambda pid: observed)

    assert process_identity.verify_process_identity(identity) == "VERIFIED"


@pytest.mark.parametrize(
    "field,value",
    [
        ("process_create_time", 133_000_000_000_000_001),
        ("spawn_cmd_sha256", "0" * 64),
        ("process_exe", r"C:\Other\python.exe"),
    ],
)
def test_verify_rejects_mismatched_identity(monkeypatch, field, value):
    identity = complete_identity()
    observed = {
        "process_create_time": identity["process_create_time"],
        "process_exe": identity["process_exe"],
        "command_line": subprocess.list2cmdline(
            [sys.executable, "run.py", "--config", "config.json"]
        ),
    }
    observed[{"process_create_time": "process_create_time", "spawn_cmd_sha256": "command_line", "process_exe": "process_exe"}[field]] = value
    if field == "spawn_cmd_sha256":
        observed["command_line"] = subprocess.list2cmdline([sys.executable, "other.py"])
    monkeypatch.setattr(process_identity, "inspect_process", lambda pid: observed)

    assert process_identity.verify_process_identity(identity) == "MISMATCH"


def test_verify_missing_identity_is_unknown_without_system_call(monkeypatch):
    monkeypatch.setattr(
        process_identity,
        "inspect_process",
        lambda pid: pytest.fail("missing identity must not probe a PID"),
    )

    assert process_identity.verify_process_identity({"process_pid": 4242}) == "UNKNOWN"


def test_verify_inspection_failure_is_unknown(monkeypatch):
    def fail(_pid):
        raise process_identity.ProcessIdentityError("access denied")

    monkeypatch.setattr(process_identity, "inspect_process", fail)

    assert process_identity.verify_process_identity(complete_identity()) == "UNKNOWN"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows real-child identity validation")
def test_real_windows_child_identity_round_trip():
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        identity = process_identity.capture_process_identity(child.pid, child.args)
        assert process_identity.verify_process_identity(identity) == "VERIFIED"
    finally:
        child.kill()
        child.wait(timeout=5)
