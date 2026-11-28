import re
from types import SimpleNamespace

import pytest
from flask import Flask

from app.api import simulation as simulation_api
from app.services.simulation_manager import SimulationStatus
from app.services.simulation_ipc import IPCCommandConflict, IPCResponseConflict


VALID_ID = "123e4567-e89b-42d3-a456-426614174000"
UUID_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


@pytest.fixture
def api_harness(monkeypatch):
    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(simulation_api.simulation_bp, url_prefix="/api/simulation")
    state = SimpleNamespace(status=SimulationStatus.RUNNING)
    saved = []
    calls = []
    manager = SimpleNamespace(
        get_simulation=lambda simulation_id: state,
        _save_simulation_state=lambda value: saved.append(value),
    )
    monkeypatch.setattr(simulation_api, "SimulationManager", lambda: manager)

    def close_result(**kwargs):
        calls.append(kwargs)
        return {
            "success": True,
            "message": "closed",
            "command_id": kwargs.get("command_id") or VALID_ID,
            "environment_state": "CLOSED",
        }

    monkeypatch.setattr(simulation_api.SimulationRunner, "close_simulation_env", close_result)
    return app.test_client(), state, saved, calls


def assert_request_id(payload):
    assert UUID_PATTERN.fullmatch(payload["request_id"])


def assert_control_error(response, http_status, code, retry_mode):
    assert response.status_code == http_status
    payload = response.get_json()
    assert payload["success"] is False
    assert payload["code"] == code
    assert payload["status"] == http_status
    assert payload["retry_mode"] == retry_mode
    assert payload["retryable"] is False
    assert_request_id(payload)
    return payload


def test_close_success_does_not_complete_running_simulation(api_harness):
    client, state, saved, calls = api_harness

    response = client.post(
        "/api/simulation/close-env",
        json={"simulation_id": "sim_test", "command_id": VALID_ID},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["success"] is True
    assert payload["data"]["environment_closed"] is True
    assert payload["data"]["simulation_completed"] is False
    assert payload["data"]["simulation_status"] == "running"
    assert payload["data"]["command_id"] == VALID_ID
    assert_request_id(payload)
    assert calls[0]["command_id"] == VALID_ID
    assert state.status == SimulationStatus.RUNNING
    assert saved == []


def test_close_business_failure_remains_http_200(api_harness, monkeypatch):
    client, _, _, _ = api_harness
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "close_simulation_env",
        lambda **kwargs: {
            "success": False,
            "code": "CLOSE_TIMEOUT",
            "command_id": VALID_ID,
            "environment_state": "UNKNOWN",
        },
    )

    response = client.post(
        "/api/simulation/close-env",
        json={"simulation_id": "sim_test", "command_id": VALID_ID},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["success"] is False
    assert payload["data"]["environment_state"] == "UNKNOWN"
    assert payload["data"]["command_id"] == VALID_ID
    assert_request_id(payload)


@pytest.mark.parametrize(
    "command_id",
    ["cid-retry", "../escape", VALID_ID.upper(), VALID_ID + ":stream", "CON"],
)
def test_close_rejects_invalid_command_id_before_runner(api_harness, command_id):
    client, _, saved, calls = api_harness

    response = client.post(
        "/api/simulation/close-env",
        json={"simulation_id": "sim_test", "command_id": command_id},
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert payload["success"] is False
    assert_request_id(payload)
    assert "traceback" not in payload
    assert calls == []
    assert saved == []


@pytest.mark.parametrize("timeout", ["30", True, 0, -1, float("nan"), float("inf")])
def test_close_rejects_invalid_timeout_before_runner(api_harness, timeout):
    client, _, _, calls = api_harness

    response = client.post(
        "/api/simulation/close-env",
        json={"simulation_id": "sim_test", "timeout": timeout},
    )

    assert response.status_code == 400
    assert response.get_json()["success"] is False
    assert_request_id(response.get_json())
    assert calls == []


def test_close_value_error_is_unconfirmed_business_failure(api_harness, monkeypatch):
    client, _, _, _ = api_harness
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "close_simulation_env",
        lambda **kwargs: (_ for _ in ()).throw(ValueError("simulation missing")),
    )

    response = client.post("/api/simulation/close-env", json={"simulation_id": "missing"})

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["success"] is False
    assert payload["code"] == "CLOSE_UNCONFIRMED"
    assert payload["error"] == "simulation missing"
    assert payload["retry_mode"] == "RECONCILE"
    assert_request_id(payload)


def test_close_internal_error_does_not_leak_traceback(api_harness, monkeypatch):
    client, _, _, _ = api_harness

    def fail(**kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(simulation_api.SimulationRunner, "close_simulation_env", fail)

    response = client.post("/api/simulation/close-env", json={"simulation_id": "sim_test"})

    assert response.status_code == 500
    payload = response.get_json()
    assert payload["success"] is False
    assert "traceback" not in payload
    assert "secret internal detail" not in response.get_data(as_text=True)
    assert_request_id(payload)


@pytest.mark.parametrize("conflict_type", [IPCCommandConflict, IPCResponseConflict])
def test_close_ipc_conflict_returns_409(api_harness, monkeypatch, conflict_type):
    client, _, _, _ = api_harness

    def conflict(**kwargs):
        raise conflict_type("command evidence conflict")

    monkeypatch.setattr(simulation_api.SimulationRunner, "close_simulation_env", conflict)

    response = client.post(
        "/api/simulation/close-env",
        json={"simulation_id": "sim_test", "command_id": VALID_ID},
    )

    assert response.status_code == 409
    payload = response.get_json()
    assert payload["success"] is False
    assert payload["command_id"] == VALID_ID
    assert_request_id(payload)
    assert "traceback" not in payload


def test_unknown_route_returns_404(api_harness):
    client, _, _, _ = api_harness

    response = client.post("/api/simulation/no/such/route", json={})

    assert response.status_code == 404


def test_start_preflight_failure_uses_structured_control_error(api_harness, monkeypatch):
    client, _, saved, _ = api_harness
    monkeypatch.setattr(
        simulation_api,
        "_check_simulation_launch_preflight",
        lambda *_args: (
            False,
            {
                "code": "PREFLIGHT_FAILED",
                "error": "twitter profile missing",
                "stage": "launch_preflight",
                "platform": "twitter",
            },
        ),
    )

    response = client.post(
        "/api/simulation/start",
        json={"simulation_id": "sim_test", "platform": "twitter"},
    )

    payload = assert_control_error(response, 400, "PREFLIGHT_FAILED", "FIX_REQUEST")
    assert payload["stage"] == "launch_preflight"
    assert payload["platform"] == "twitter"
    assert saved == []


def test_start_terminal_run_state_uses_structured_control_error(api_harness, monkeypatch):
    client, _, _, _ = api_harness
    monkeypatch.setattr(simulation_api, "_check_simulation_launch_preflight", lambda *_args: (True, {}))
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "get_run_state",
        lambda _value: SimpleNamespace(runner_status=simulation_api.RunnerStatus.FAILED),
    )

    response = client.post("/api/simulation/start", json={"simulation_id": "sim_test"})

    payload = assert_control_error(response, 409, "RUN_STATE_CONFLICT", "QUERY_ONLY")
    assert payload["runner_status"] == "failed"


def test_start_active_run_without_force_uses_structured_control_error(api_harness, monkeypatch):
    client, _, _, _ = api_harness
    monkeypatch.setattr(simulation_api, "_check_simulation_launch_preflight", lambda *_args: (True, {}))
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "get_run_state",
        lambda _value: SimpleNamespace(runner_status=simulation_api.RunnerStatus.RUNNING),
    )
    monkeypatch.setattr(simulation_api.ZepGraphMemoryManager, "get_updater", lambda _value: None)

    response = client.post("/api/simulation/start", json={"simulation_id": "sim_test"})

    payload = assert_control_error(response, 400, "RUN_STATE_CONFLICT", "FIX_REQUEST")
    assert payload["runner_status"] == "running"


def test_force_start_pending_stop_uses_structured_control_error(api_harness, monkeypatch):
    client, _, saved, _ = api_harness
    monkeypatch.setattr(simulation_api, "_check_simulation_launch_preflight", lambda *_args: (True, {}))
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "get_run_state",
        lambda _value: SimpleNamespace(runner_status=simulation_api.RunnerStatus.STOPPING),
    )
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "stop_simulation",
        lambda _value: (_ for _ in ()).throw(
            simulation_api.SimulationStopPending("still draining")
        ),
    )

    response = client.post(
        "/api/simulation/start",
        json={"simulation_id": "sim_test", "force": True},
    )

    payload = assert_control_error(response, 409, "STOP_PENDING", "QUERY_ONLY")
    assert payload["pending"] is True
    assert payload["runner_status"] == "stopping"
    assert saved == []


def test_start_updater_conflict_uses_structured_control_error(api_harness, monkeypatch):
    client, _, _, _ = api_harness
    monkeypatch.setattr(simulation_api, "_check_simulation_launch_preflight", lambda *_args: (True, {}))
    monkeypatch.setattr(simulation_api.SimulationRunner, "get_run_state", lambda _value: None)
    monkeypatch.setattr(simulation_api.ZepGraphMemoryManager, "get_updater", lambda _value: object())

    response = client.post("/api/simulation/start", json={"simulation_id": "sim_test"})

    assert_control_error(response, 409, "RUN_STATE_CONFLICT", "QUERY_ONLY")


@pytest.mark.parametrize(
    "terminal_status",
    [
        SimulationStatus.COMPLETED,
        SimulationStatus.STOPPED,
        SimulationStatus.FAILED,
    ],
)
def test_start_rejects_terminal_simulation_before_restart_or_cleanup(
    api_harness, monkeypatch, terminal_status
):
    client, state, saved, _ = api_harness
    state.status = terminal_status

    def unexpected(*args, **kwargs):
        raise AssertionError("terminal simulation must not be restarted or cleaned")

    monkeypatch.setattr(simulation_api.SimulationRunner, "start_simulation", unexpected)
    monkeypatch.setattr(simulation_api.SimulationRunner, "cleanup_simulation_logs", unexpected)

    response = client.post(
        "/api/simulation/start",
        json={"simulation_id": "sim_test", "force": True},
    )

    assert response.status_code == 409
    assert response.get_json()["success"] is False
    assert response.get_json()["simulation_status"] == terminal_status.value
    assert "traceback" not in response.get_json()
    assert saved == []


def test_force_start_stops_existing_run_but_rejects_in_place_restart(api_harness, monkeypatch):
    client, state, saved, _ = api_harness
    run_state = SimpleNamespace(runner_status=simulation_api.RunnerStatus.RUNNING)
    monkeypatch.setattr(simulation_api, "_check_simulation_launch_preflight", lambda *args: (True, {}))
    monkeypatch.setattr(simulation_api, "_check_simulation_prepared", lambda value: (True, {}))
    monkeypatch.setattr(simulation_api.SimulationRunner, "get_run_state", lambda value: run_state)
    monkeypatch.setattr(
        simulation_api.ZepGraphMemoryManager,
        "get_updater",
        classmethod(lambda cls, value: None),
    )

    stopped = []
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "stop_simulation",
        classmethod(lambda cls, value: stopped.append(value) or SimpleNamespace(runner_status=simulation_api.RunnerStatus.STOPPED)),
    )

    def unexpected(*args, **kwargs):
        raise AssertionError("existing run must not be restarted or cleaned")

    monkeypatch.setattr(simulation_api.SimulationRunner, "start_simulation", unexpected)
    monkeypatch.setattr(simulation_api.SimulationRunner, "cleanup_simulation_logs", unexpected)

    response = client.post(
        "/api/simulation/start",
        json={"simulation_id": "sim_test", "force": True},
    )

    assert response.status_code == 409
    assert response.get_json()["success"] is False
    assert "new simulation_id" in response.get_json()["error"]
    assert stopped == ["sim_test"]
    assert state.status == SimulationStatus.RUNNING
    assert saved == []
