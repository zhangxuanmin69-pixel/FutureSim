import subprocess
import sys

import pytest

from app.services import process_identity
from app.services.simulation_runner import (
    RunnerStatus,
    SimulationRunState,
    SimulationRunner,
    SimulationStopRecoveryUnknown,
    SimulationStopStateConflict,
)


class FakeProcess:
    def __init__(self, pid=4242, returncode=None):
        self.pid = pid
        self.returncode = returncode
        self.terminate_calls = 0

    def poll(self):
        return self.returncode


@pytest.fixture
def isolated_runner(monkeypatch, tmp_path):
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "_run_states", {})
    monkeypatch.setattr(SimulationRunner, "_processes", {})
    monkeypatch.setattr(SimulationRunner, "_monitor_threads", {})
    monkeypatch.setattr(SimulationRunner, "_action_queues", {})
    monkeypatch.setattr(SimulationRunner, "_stdout_files", {})
    monkeypatch.setattr(SimulationRunner, "_stderr_files", {})
    monkeypatch.setattr(SimulationRunner, "_graph_memory_enabled", {})
    monkeypatch.setattr(SimulationRunner, "_manual_stop_requests", set())
    monkeypatch.setattr(SimulationRunner, "_cleanup_done", False)
    monkeypatch.setattr(
        "app.services.simulation_runner.ZepGraphMemoryManager.get_simulation_ids",
        lambda: [],
    )
    monkeypatch.setattr(SimulationRunner, "_sync_simulation_status", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "app.services.simulation_runner.ZepGraphMemoryManager.get_updater",
        lambda *args: None,
    )
    return tmp_path


def verified_state(simulation_id="sim-guard"):
    identity = {
        "process_pid": 4242,
        "process_create_time": 133_000_000_000_000_000,
        "spawn_cmd_sha256": "a" * 64,
        "process_exe": r"C:\Python\python.exe",
        "process_started_at": "2026-11-28T10:00:00+00:00",
        "launcher_pid": 1234,
        "process_platform": "win32",
    }
    return SimulationRunState(simulation_id, runner_status=RunnerStatus.RUNNING, **identity)


def test_stop_verifies_identity_before_terminating_live_handle(isolated_runner, monkeypatch):
    state = verified_state()
    SimulationRunner._save_run_state(state)
    process = FakeProcess()
    SimulationRunner._processes[state.simulation_id] = process
    calls = []
    monkeypatch.setattr(process_identity, "verify_process_identity", lambda identity: calls.append(identity) or "VERIFIED")

    def terminate(_process, _simulation_id):
        _process.returncode = 0

    monkeypatch.setattr(SimulationRunner, "_terminate_process", staticmethod(terminate))

    result = SimulationRunner.stop_simulation(state.simulation_id)

    assert result.runner_status == RunnerStatus.STOPPED
    assert calls[0]["process_pid"] == state.process_pid
    assert calls[0]["process_create_time"] == state.process_create_time
    assert calls[0]["spawn_cmd_sha256"] == state.spawn_cmd_sha256


@pytest.mark.parametrize("verdict", ["UNKNOWN", "MISMATCH"])
def test_stop_refuses_to_signal_unverified_live_handle(isolated_runner, monkeypatch, verdict):
    state = verified_state()
    SimulationRunner._save_run_state(state)
    process = FakeProcess()
    SimulationRunner._processes[state.simulation_id] = process
    monkeypatch.setattr(process_identity, "verify_process_identity", lambda identity: verdict)
    monkeypatch.setattr(
        SimulationRunner,
        "_terminate_process",
        lambda *args, **kwargs: pytest.fail("unverified process must not be signaled"),
    )

    with pytest.raises(SimulationStopRecoveryUnknown):
        SimulationRunner.stop_simulation(state.simulation_id)

    assert state.runner_status == RunnerStatus.RUNNING
    assert process.terminate_calls == 0


def test_stop_after_restart_with_verified_live_process_uses_safe_handle_path(isolated_runner, monkeypatch):
    state = verified_state("sim-restart-live")
    SimulationRunner._save_run_state(state)
    monkeypatch.setattr(process_identity, "verify_process_identity", lambda identity: "VERIFIED")
    calls = []
    monkeypatch.setattr(
        SimulationRunner,
        "_terminate_persisted_process",
        classmethod(lambda cls, identity: calls.append(identity)),
    )

    result = SimulationRunner.stop_simulation(state.simulation_id)

    assert result.runner_status == RunnerStatus.STOPPED
    assert calls[0]["process_pid"] == state.process_pid
    assert calls[0]["process_create_time"] == state.process_create_time
    assert calls[0]["spawn_cmd_sha256"] == state.spawn_cmd_sha256


def test_stop_after_restart_with_proven_exited_process_does_not_signal(isolated_runner, monkeypatch):
    state = verified_state("sim-restart-exited")
    SimulationRunner._save_run_state(state)
    monkeypatch.setattr(process_identity, "verify_process_identity", lambda identity: "EXITED")
    monkeypatch.setattr(
        SimulationRunner,
        "_terminate_persisted_process",
        lambda *args, **kwargs: pytest.fail("exited process must not be signaled"),
    )

    result = SimulationRunner.stop_simulation(state.simulation_id)

    assert result.runner_status == RunnerStatus.STOPPED


def test_stop_after_restart_with_unknown_identity_preserves_state(isolated_runner, monkeypatch):
    state = verified_state("sim-restart-unknown")
    SimulationRunner._save_run_state(state)
    state_file = isolated_runner / state.simulation_id / "run_state.json"
    before = state_file.read_bytes()
    monkeypatch.setattr(process_identity, "verify_process_identity", lambda identity: "UNKNOWN")

    with pytest.raises(SimulationStopRecoveryUnknown):
        SimulationRunner.stop_simulation(state.simulation_id)

    assert state_file.read_bytes() == before
    assert state.runner_status == RunnerStatus.RUNNING


def test_stopped_state_rejects_verified_live_identity_after_restart(isolated_runner, monkeypatch):
    state = verified_state("sim-stopped-live")
    state.runner_status = RunnerStatus.STOPPED
    SimulationRunner._save_run_state(state)
    monkeypatch.setattr(process_identity, "verify_process_identity", lambda identity: "VERIFIED")

    with pytest.raises(SimulationStopStateConflict, match="STOPPED"):
        SimulationRunner.stop_simulation(state.simulation_id)

    assert state.runner_status == RunnerStatus.STOPPED


@pytest.mark.parametrize("verdict", ["UNKNOWN", "MISMATCH"])
def test_stopped_state_does_not_claim_success_with_unverified_identity(
    isolated_runner, monkeypatch, verdict
):
    state = verified_state("sim-stopped-unverified")
    state.runner_status = RunnerStatus.STOPPED
    SimulationRunner._save_run_state(state)
    monkeypatch.setattr(process_identity, "verify_process_identity", lambda identity: verdict)

    with pytest.raises(SimulationStopRecoveryUnknown):
        SimulationRunner.stop_simulation(state.simulation_id)

    assert state.runner_status == RunnerStatus.STOPPED


def test_stopped_state_accepts_proven_exited_identity(isolated_runner, monkeypatch):
    state = verified_state("sim-stopped-exited")
    state.runner_status = RunnerStatus.STOPPED
    SimulationRunner._save_run_state(state)
    monkeypatch.setattr(process_identity, "verify_process_identity", lambda identity: "EXITED")

    assert SimulationRunner.stop_simulation(state.simulation_id) is state


@pytest.mark.skipif(sys.platform != "win32", reason="Windows real-child process-tree Stop validation")
def test_real_windows_child_tree_can_be_stopped_after_runner_restart(isolated_runner):
    parent = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess, sys, time; "
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
            "print(child.pid, flush=True); time.sleep(30)",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    child_pid = None
    try:
        child_pid = int(parent.stdout.readline().strip())
        identity = process_identity.capture_process_identity(parent.pid, parent.args)
        state = SimulationRunState("sim-real-tree", runner_status=RunnerStatus.RUNNING, **identity)
        SimulationRunner._save_run_state(state)

        result = SimulationRunner.stop_simulation(state.simulation_id)

        assert result.runner_status == RunnerStatus.STOPPED
        parent.wait(timeout=5)
        with pytest.raises(process_identity.ProcessNotFound):
            process_identity.inspect_process(child_pid)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)
        if child_pid is not None:
            try:
                process_identity.inspect_process(child_pid)
            except process_identity.ProcessNotFound:
                pass
            else:
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(child_pid)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )


def test_cleanup_does_not_terminate_live_process_without_state_identity(isolated_runner, monkeypatch):
    process = FakeProcess()
    SimulationRunner._processes["sim-no-state"] = process
    monkeypatch.setattr(SimulationRunner, "get_run_state", classmethod(lambda cls, _sid: None))
    monkeypatch.setattr(
        "app.services.simulation_runner.ZepGraphMemoryManager.get_simulation_ids",
        lambda: [],
    )
    monkeypatch.setattr(
        SimulationRunner,
        "_terminate_process",
        lambda *args, **kwargs: pytest.fail("unidentified process must not be terminated"),
    )

    SimulationRunner.cleanup_all_simulations()

    assert SimulationRunner._processes["sim-no-state"] is process
    assert process.terminate_calls == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows real-child Stop validation")
def test_real_windows_child_can_be_stopped_after_runner_restart(isolated_runner):
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        identity = process_identity.capture_process_identity(child.pid, child.args)
        state = SimulationRunState("sim-real-restart", runner_status=RunnerStatus.RUNNING, **identity)
        SimulationRunner._save_run_state(state)

        result = SimulationRunner.stop_simulation(state.simulation_id)

        assert result.runner_status == RunnerStatus.STOPPED
        child.wait(timeout=5)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
