import json

import pytest

from app.services.simulation_manager import SimulationManager, SimulationState, SimulationStatus
from app.services.simulation_ipc import (
    CommandStatus,
    CommandType,
    IPCCommand,
    IPCResponse,
    atomic_write_json,
    compute_command_fingerprint,
)
from app.services.simulation_runner import RunnerStatus, SimulationRunner, SimulationRunState
from app.services.zep_graph_memory_updater import ZepGraphMemoryManager


def test_manager_read_does_not_create_directories(tmp_path, monkeypatch):
    data_dir = tmp_path / "missing"
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(data_dir))

    manager = SimulationManager()

    assert manager.get_simulation("sim_missing") is None
    assert not data_dir.exists()


def test_status_projection_does_not_overwrite_completed_simulation(tmp_path, monkeypatch):
    simulation_id = "sim_test"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.COMPLETED)
    monkeypatch.setattr(SimulationRunner, "_run_states", {simulation_id: state})
    simulation = type(
        "Simulation",
        (),
        {"status": SimulationStatus.COMPLETED, "error": None},
    )()
    saved = []
    manager = type(
        "Manager",
        (),
        {
            "get_simulation": lambda self, value: simulation,
            "_save_simulation_state": lambda self, value: saved.append(value),
        },
    )()
    monkeypatch.setattr("app.services.simulation_manager.SimulationManager", lambda: manager)

    SimulationRunner._sync_simulation_status(simulation_id, RunnerStatus.STOPPING)

    assert simulation.status == SimulationStatus.COMPLETED
    assert saved == []


def test_cleanup_does_not_rewrite_completed_run_for_retained_updater(tmp_path, monkeypatch):
    simulation_id = "sim_test"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.COMPLETED)
    saved = []
    stopped = []
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "_run_states", {simulation_id: state})
    monkeypatch.setattr(SimulationRunner, "_processes", {})
    monkeypatch.setattr(SimulationRunner, "_monitor_threads", {})
    monkeypatch.setattr(SimulationRunner, "_graph_memory_enabled", {})
    monkeypatch.setattr(SimulationRunner, "_cleanup_done", False)
    monkeypatch.setattr(
        SimulationRunner,
        "_save_run_state",
        classmethod(lambda cls, value: saved.append(value.runner_status)),
    )
    monkeypatch.setattr(ZepGraphMemoryManager, "get_simulation_ids", classmethod(lambda cls: [simulation_id]))
    monkeypatch.setattr(ZepGraphMemoryManager, "get_updater", classmethod(lambda cls, value: object()))
    monkeypatch.setattr(
        ZepGraphMemoryManager,
        "stop_updater",
        classmethod(lambda cls, value: stopped.append(value)),
    )

    SimulationRunner.cleanup_all_simulations()

    assert state.runner_status == RunnerStatus.COMPLETED
    assert saved == []
    assert stopped == [simulation_id]


def test_close_missing_environment_fact_is_unknown_not_success(tmp_path, monkeypatch):
    simulation_id = "sim_test"
    simulation_dir = tmp_path / simulation_id
    simulation_dir.mkdir()
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))

    def unexpected_client(*args, **kwargs):
        raise AssertionError("IPC client must not be created without an alive environment fact")

    monkeypatch.setattr("app.services.simulation_runner.SimulationIPCClient", unexpected_client)

    result = SimulationRunner.close_simulation_env(simulation_id, command_id="123e4567-e89b-42d3-a456-426614174000")

    assert result["success"] is False
    assert result["environment_state"] == "UNKNOWN"
    assert result["already_closed"] is not True


def test_close_explicit_closed_fact_without_response_is_not_success(tmp_path, monkeypatch):
    simulation_id = "sim_test"
    command_id = "123e4567-e89b-42d3-a456-426614174000"
    simulation_dir = tmp_path / simulation_id
    simulation_dir.mkdir()
    (simulation_dir / "env_status.json").write_text(
        json.dumps({"status": "closed", "timestamp": "2026-11-28T00:00:00"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))

    result = SimulationRunner.close_simulation_env(simulation_id, command_id=command_id)

    assert result["success"] is False
    assert result["code"] == "CLOSE_UNCONFIRMED"
    assert result["environment_state"] == "CLOSED"
    assert result["already_closed"] is False
    assert result["command_id"] == command_id
    assert not (simulation_dir / "ipc_commands").exists()
    assert not (simulation_dir / "ipc_responses").exists()


def test_close_explicit_closed_fact_with_completed_response_is_idempotent(tmp_path, monkeypatch):
    simulation_id = "sim_test"
    command_id = "123e4567-e89b-42d3-a456-426614174000"
    simulation_dir = tmp_path / simulation_id
    simulation_dir.mkdir()
    (simulation_dir / "env_status.json").write_text(
        json.dumps({"status": "closed"}), encoding="utf-8"
    )
    command = IPCCommand(
        command_id,
        CommandType.CLOSE_ENV,
        {},
        compute_command_fingerprint(CommandType.CLOSE_ENV, {}),
    )
    atomic_write_json(str(simulation_dir / "ipc_commands" / f"{command_id}.json"), command.to_dict())
    atomic_write_json(
        str(simulation_dir / "ipc_responses" / f"{command_id}.json"),
        IPCResponse(command_id, CommandStatus.COMPLETED, result={"closed": True}).to_dict(),
    )
    before = {
        str(path.relative_to(simulation_dir)): path.read_bytes()
        for path in simulation_dir.rglob("*")
        if path.is_file()
    }
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))

    result = SimulationRunner.close_simulation_env(simulation_id, command_id=command_id)

    assert result["success"] is True
    assert result["already_closed"] is True
    assert result["command_id"] == command_id
    assert before == {
        str(path.relative_to(simulation_dir)): path.read_bytes()
        for path in simulation_dir.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize(
    "payload",
    [[], None, "alive", 1, True, {}, {"status": "bogus"}, {"status": None}],
)
def test_environment_detail_rejects_invalid_json_shapes(tmp_path, monkeypatch, payload):
    simulation_dir = tmp_path / "sim_test"
    simulation_dir.mkdir()
    (simulation_dir / "env_status.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))

    detail = SimulationRunner.get_env_status_detail("sim_test")

    assert detail["status"] == "unknown"
    assert detail["twitter_available"] is False
    assert detail["reddit_available"] is False


def test_failed_run_with_retained_updater_cannot_be_rewritten(tmp_path, monkeypatch):
    simulation_id = "sim_test"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.FAILED)
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "_run_states", {simulation_id: state})
    monkeypatch.setattr(SimulationRunner, "_processes", {})
    monkeypatch.setattr(SimulationRunner, "_monitor_threads", {})
    monkeypatch.setattr(ZepGraphMemoryManager, "get_updater", classmethod(lambda cls, value: object()))

    def unexpected(*args, **kwargs):
        raise AssertionError("FAILED run must not be rewritten")

    monkeypatch.setattr(SimulationRunner, "_save_run_state", unexpected)
    monkeypatch.setattr("app.services.simulation_manager.SimulationManager", unexpected)

    with pytest.raises(ValueError, match="模拟未在运行"):
        SimulationRunner.stop_simulation(simulation_id)

    assert state.runner_status == RunnerStatus.FAILED
    assert not (tmp_path / simulation_id / "run_state.json").exists()


def test_run_state_persistence_uses_atomic_writer(tmp_path, monkeypatch):
    simulation_id = "sim_test"
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.RUNNING)
    calls = []
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "_run_states", {})

    def record(path, payload):
        calls.append((path, payload))
        atomic_write_json(path, payload)

    monkeypatch.setattr("app.services.simulation_runner.atomic_write_json", record)

    SimulationRunner._save_run_state(state)

    assert calls == [(str(tmp_path / simulation_id / "run_state.json"), state.to_detail_dict())]
    assert json.loads((tmp_path / simulation_id / "run_state.json").read_text(encoding="utf-8"))["runner_status"] == "running"
    assert not list((tmp_path / simulation_id).glob("*.tmp"))


def test_manager_state_persistence_uses_atomic_writer(tmp_path, monkeypatch):
    state = SimulationState(simulation_id="sim_test", project_id="proj-1", graph_id="graph-1")
    calls = []
    manager = SimulationManager()
    monkeypatch.setattr(manager, "SIMULATION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(manager, "_simulations", {})

    def record(path, payload):
        calls.append((path, payload))
        atomic_write_json(path, payload)

    monkeypatch.setattr("app.services.simulation_manager.atomic_write_json", record)

    manager._save_simulation_state(state)

    assert calls == [(str(tmp_path / "sim_test" / "state.json"), state.to_dict())]
    assert json.loads((tmp_path / "sim_test" / "state.json").read_text(encoding="utf-8"))["simulation_id"] == "sim_test"
    assert not list((tmp_path / "sim_test").glob("*.tmp"))


@pytest.mark.parametrize(
    "terminal_status",
    [RunnerStatus.COMPLETED, RunnerStatus.STOPPED, RunnerStatus.FAILED],
)
def test_runner_rejects_terminal_restart_before_process_or_state_write(
    tmp_path, monkeypatch, terminal_status
):
    simulation_id = "sim_test"
    simulation_dir = tmp_path / simulation_id
    simulation_dir.mkdir()
    (simulation_dir / "simulation_config.json").write_text(
        json.dumps({"time_config": {"total_simulation_hours": 1, "minutes_per_round": 30}}),
        encoding="utf-8",
    )
    existing = SimulationRunState(simulation_id, runner_status=terminal_status)
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "_run_states", {simulation_id: existing})
    monkeypatch.setattr(ZepGraphMemoryManager, "get_updater", classmethod(lambda cls, value: None))

    def unexpected(*args, **kwargs):
        raise AssertionError("terminal restart must not write state or start a process")

    monkeypatch.setattr(SimulationRunner, "_save_run_state", unexpected)
    monkeypatch.setattr("app.services.simulation_runner.subprocess.Popen", unexpected)

    with pytest.raises(ValueError, match="终态模拟不得重新启动"):
        SimulationRunner.start_simulation(simulation_id)

    assert existing.runner_status == terminal_status
    assert not (simulation_dir / "run_state.json").exists()
    assert not (simulation_dir / "simulation.log").exists()


def test_cleanup_logs_fails_closed_and_preserves_all_evidence(tmp_path, monkeypatch):
    simulation_id = "sim_test"
    simulation_dir = tmp_path / simulation_id
    protected_files = [
        "run_state.json",
        "simulation.log",
        "twitter_simulation.db",
        "reddit_simulation.db",
        "env_status.json",
        "twitter/actions.jsonl",
        "reddit/actions.jsonl",
        "ipc_commands/123e4567-e89b-42d3-a456-426614174000.json",
        "ipc_responses/123e4567-e89b-42d3-a456-426614174000.json",
    ]
    for relative_path in protected_files:
        path = simulation_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("protected", encoding="utf-8")
    state = SimulationRunState(simulation_id, runner_status=RunnerStatus.COMPLETED)
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "_run_states", {simulation_id: state})

    result = SimulationRunner.cleanup_simulation_logs(simulation_id)

    assert result["success"] is False
    assert result["code"] == "EVIDENCE_PRESERVATION"
    assert result["cleaned_files"] == []
    assert SimulationRunner._run_states[simulation_id] is state
    for relative_path in protected_files:
        assert (simulation_dir / relative_path).read_text(encoding="utf-8") == "protected"
