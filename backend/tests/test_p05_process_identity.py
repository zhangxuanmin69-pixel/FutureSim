import subprocess

import pytest

from app.services import simulation_runner as runner_module
from app.services.simulation_runner import RunnerStatus, SimulationRunState, SimulationRunner


class FakeProcess:
    def __init__(self, *, pid=4242, returncode=None, poll_error=None):
        self.pid = pid
        self.returncode = returncode
        self.poll_error = poll_error
        self.poll_calls = 0
        self.terminate_calls = 0
        self.kill_calls = 0

    def poll(self):
        self.poll_calls += 1
        if self.poll_error is not None:
            raise self.poll_error
        return self.returncode

    def terminate(self):
        self.terminate_calls += 1
        self.returncode = 0

    def kill(self):
        self.kill_calls += 1
        self.returncode = -9

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("fake", timeout)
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
    monkeypatch.setattr(SimulationRunner, "_sync_simulation_status", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner_module.ZepGraphMemoryManager, "get_updater", lambda *args: None)
    monkeypatch.setattr(runner_module.ZepGraphMemoryManager, "get_simulation_ids", lambda: [])
    return tmp_path


def publish_state(tmp_path, state):
    SimulationRunner._save_run_state(state)
    return tmp_path / state.simulation_id / "run_state.json"


def running_state(simulation_id):
    return SimulationRunState(
        simulation_id,
        runner_status=RunnerStatus.RUNNING,
        process_pid=4242,
        process_create_time=133_000_000_000_000_000,
        spawn_cmd_sha256="a" * 64,
        process_exe=r"C:\Python\python.exe",
        process_started_at="2026-11-28T10:00:00+00:00",
        launcher_pid=1234,
        process_platform="win32",
    )


def test_running_list_uses_live_handles_not_persisted_pid(isolated_runner):
    simulation_id = "sim-live"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.RUNNING, process_pid=4242)
    publish_state(isolated_runner, state)
    alive = FakeProcess(pid=4242)
    exited = FakeProcess(pid=5252, returncode=0)
    SimulationRunner._processes[simulation_id] = alive
    SimulationRunner._processes["sim-exited"] = exited

    assert SimulationRunner.get_running_simulations() == [simulation_id]
    assert state.runner_status == RunnerStatus.RUNNING


def test_terminate_does_not_taskkill_an_already_exited_process(isolated_runner, monkeypatch):
    calls = []
    monkeypatch.setattr(runner_module, "IS_WINDOWS", True)
    monkeypatch.setattr(runner_module.subprocess, "run", lambda *args, **kwargs: calls.append(args))
    process = FakeProcess(returncode=0)

    SimulationRunner._terminate_process(process, "sim-exited")

    assert process.poll_calls >= 1
    assert calls == []
    assert process.terminate_calls == 0
    assert process.kill_calls == 0


def test_terminate_fails_closed_when_process_identity_cannot_be_read(isolated_runner, monkeypatch):
    calls = []
    monkeypatch.setattr(runner_module, "IS_WINDOWS", True)
    monkeypatch.setattr(runner_module.subprocess, "run", lambda *args, **kwargs: calls.append(args))
    process = FakeProcess(poll_error=PermissionError("access denied"))

    with pytest.raises(PermissionError, match="access denied"):
        SimulationRunner._terminate_process(process, "sim-denied")

    assert calls == []
    assert process.terminate_calls == 0
    assert process.kill_calls == 0


def test_stop_normal_completion_is_idempotent(isolated_runner, monkeypatch):
    simulation_id = "sim-stop"
    state = running_state(simulation_id)
    publish_state(isolated_runner, state)
    process = FakeProcess()
    SimulationRunner._processes[simulation_id] = process
    terminated = []
    monkeypatch.setattr(
        runner_module.process_identity,
        "verify_process_identity",
        lambda identity: "VERIFIED",
    )

    def terminate(_process, _simulation_id):
        terminated.append(_simulation_id)
        _process.returncode = 0

    monkeypatch.setattr(SimulationRunner, "_terminate_process", staticmethod(terminate))

    first = SimulationRunner.stop_simulation(simulation_id)
    second = SimulationRunner.stop_simulation(simulation_id)

    assert first is second
    assert first.runner_status == RunnerStatus.STOPPED
    assert terminated == [simulation_id]


def test_stop_already_exited_process_does_not_signal_pid(isolated_runner, monkeypatch):
    simulation_id = "sim-exited"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.RUNNING, process_pid=4242)
    publish_state(isolated_runner, state)
    SimulationRunner._processes[simulation_id] = FakeProcess(returncode=0)
    monkeypatch.setattr(
        SimulationRunner,
        "_terminate_process",
        lambda *args, **kwargs: pytest.fail("exited process must not be terminated"),
    )

    result = SimulationRunner.stop_simulation(simulation_id)

    assert result.runner_status == RunnerStatus.STOPPED


def test_stop_after_runner_restart_with_old_pid_remains_unknown(isolated_runner):
    simulation_id = "sim-restart"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.RUNNING, process_pid=4242)
    state_file = publish_state(isolated_runner, state)
    before = state_file.read_bytes()
    SimulationRunner._run_states.clear()
    SimulationRunner._processes.clear()

    with pytest.raises(RuntimeError, match="无法确认|UNKNOWN"):
        SimulationRunner.stop_simulation(simulation_id)

    assert state_file.read_bytes() == before
    assert SimulationRunner.get_run_state(simulation_id).runner_status == RunnerStatus.RUNNING


def test_stop_refuses_success_when_terminal_state_has_live_process(isolated_runner, monkeypatch):
    simulation_id = "sim-conflict"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.STOPPED, process_pid=4242)
    state_file = publish_state(isolated_runner, state)
    before = state_file.read_bytes()
    SimulationRunner._processes[simulation_id] = FakeProcess()
    monkeypatch.setattr(
        SimulationRunner,
        "_terminate_process",
        lambda *args, **kwargs: pytest.fail("conflicting live process must not be cleaned implicitly"),
    )

    with pytest.raises(RuntimeError, match="STOPPED|stopped"):
        SimulationRunner.stop_simulation(simulation_id)

    assert state_file.read_bytes() == before
    assert state.runner_status == RunnerStatus.STOPPED


def test_stop_termination_exception_does_not_publish_stopped(isolated_runner, monkeypatch):
    simulation_id = "sim-stop-error"
    state = running_state(simulation_id)
    state_file = publish_state(isolated_runner, state)
    SimulationRunner._processes[simulation_id] = FakeProcess()
    monkeypatch.setattr(
        runner_module.process_identity,
        "verify_process_identity",
        lambda identity: "VERIFIED",
    )

    def fail(*args, **kwargs):
        raise RuntimeError("terminate failed")

    monkeypatch.setattr(SimulationRunner, "_terminate_process", fail)

    with pytest.raises(RuntimeError, match="terminate failed"):
        SimulationRunner.stop_simulation(simulation_id)

    assert state.runner_status == RunnerStatus.STOPPING
    assert "stopped" not in state_file.read_text(encoding="utf-8")


def test_monitor_abnormal_exit_publishes_failed(isolated_runner):
    simulation_id = "sim-abnormal"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.RUNNING, process_pid=4242)
    publish_state(isolated_runner, state)
    SimulationRunner._processes[simulation_id] = FakeProcess(returncode=7)

    SimulationRunner._monitor_simulation(simulation_id)

    assert state.runner_status == RunnerStatus.FAILED
    assert "7" in state.error
    assert simulation_id not in SimulationRunner._processes


def test_monitor_normal_exit_publishes_completed(isolated_runner):
    simulation_id = "sim-normal"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.RUNNING, process_pid=4242)
    publish_state(isolated_runner, state)
    SimulationRunner._processes[simulation_id] = FakeProcess(returncode=0)

    SimulationRunner._monitor_simulation(simulation_id)

    assert state.runner_status == RunnerStatus.COMPLETED
    assert simulation_id not in SimulationRunner._processes


def test_monitor_does_not_overwrite_existing_failed_terminal_state(isolated_runner):
    simulation_id = "sim-terminal"
    state = SimulationRunState(
        simulation_id,
        runner_status=RunnerStatus.FAILED,
        process_pid=4242,
        error="original failure",
    )
    publish_state(isolated_runner, state)
    SimulationRunner._processes[simulation_id] = FakeProcess(returncode=0)

    SimulationRunner._monitor_simulation(simulation_id)

    assert state.runner_status == RunnerStatus.FAILED
    assert state.error == "original failure"
    assert simulation_id not in SimulationRunner._processes


def test_cleanup_refuses_to_kill_live_process_attached_to_terminal_state(isolated_runner, monkeypatch):
    simulation_id = "sim-terminal-live"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.COMPLETED, process_pid=4242)
    state_file = publish_state(isolated_runner, state)
    before = state_file.read_bytes()
    process = FakeProcess()
    SimulationRunner._processes[simulation_id] = process
    monkeypatch.setattr(
        runner_module.ZepGraphMemoryManager,
        "get_simulation_ids",
        lambda: [simulation_id],
    )
    monkeypatch.setattr(
        SimulationRunner,
        "_terminate_process",
        lambda *args, **kwargs: pytest.fail("terminal/live conflict must not be killed implicitly"),
    )

    SimulationRunner.cleanup_all_simulations()

    assert state.runner_status == RunnerStatus.COMPLETED
    assert state_file.read_bytes() == before
    assert process.terminate_calls == 0


@pytest.mark.skip(reason="BLOCKED: cross-boot/PID-reuse identity protocol is not approved")
def test_pid_reuse_requires_approved_boot_identity(isolated_runner):
    state = SimulationRunState("sim-reuse", runner_status=RunnerStatus.RUNNING, process_pid=4242)
    publish_state(isolated_runner, state)
    assert state.process_pid == 4242
