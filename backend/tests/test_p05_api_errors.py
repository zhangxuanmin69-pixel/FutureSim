import re
from types import SimpleNamespace

import pytest
from flask import Flask

from app.api import simulation as simulation_api
from app.services.simulation_manager import SimulationStatus
from app.services.simulation_runner import (
    SimulationStartStateConflict,
    SimulationStopPending,
    SimulationStopRecoveryUnknown,
    SimulationStopStateConflict,
)


UUID_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


@pytest.fixture
def client(monkeypatch):
    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(simulation_api.simulation_bp, url_prefix="/api/simulation")
    state = SimpleNamespace(status=SimulationStatus.READY, error=None)
    saved = []
    monkeypatch.setattr(
        simulation_api,
        "SimulationManager",
        lambda: SimpleNamespace(
            get_simulation=lambda _simulation_id: state,
            _save_simulation_state=lambda value: saved.append(value.status),
        ),
    )
    monkeypatch.setattr(simulation_api, "_check_simulation_launch_preflight", lambda *args: (True, {}))
    monkeypatch.setattr(simulation_api.SimulationRunner, "get_run_state", lambda _simulation_id: None)
    monkeypatch.setattr(simulation_api.ZepGraphMemoryManager, "get_updater", lambda _simulation_id: None)
    client = app.test_client()
    client.state = state
    client.saved = saved
    return client


def assert_error(payload, code, status, retry_mode):
    assert payload["success"] is False
    assert payload["code"] == code
    assert payload["request_id"]
    assert UUID_PATTERN.fullmatch(payload["request_id"])
    assert payload["status"] == status
    assert payload["retryable"] is False
    assert payload["retry_mode"] == retry_mode
    assert "traceback" not in payload


@pytest.mark.parametrize("endpoint", ["start", "stop", "close-env"])
@pytest.mark.parametrize(
    "kwargs",
    [
        {"data": "{", "content_type": "application/json"},
        {"json": []},
        {"json": "invalid"},
        {"json": {}},
    ],
)
def test_control_endpoints_reject_non_object_or_missing_id(client, endpoint, kwargs):
    response = client.post(f"/api/simulation/{endpoint}", **kwargs)

    assert response.status_code == 400
    payload = response.get_json()
    assert_error(payload, "INVALID_REQUEST", 400, "FIX_REQUEST")
    assert payload["message"]
    assert client.saved == []


@pytest.mark.parametrize("max_rounds", [0, -1, 1.5, "2", True, float("inf"), float("nan")])
def test_start_rejects_non_positive_or_non_integer_max_rounds(client, monkeypatch, max_rounds):
    started = []
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "start_simulation",
        lambda **kwargs: started.append(kwargs),
    )

    response = client.post(
        "/api/simulation/start",
        json={"simulation_id": "sim-1", "max_rounds": max_rounds},
    )

    assert response.status_code == 400
    payload = response.get_json()
    assert_error(payload, "INVALID_REQUEST", 400, "FIX_REQUEST")
    assert started == []


def test_start_rejects_terminal_simulation_before_preflight(client, monkeypatch):
    client.state.status = SimulationStatus.COMPLETED
    preflight = []
    monkeypatch.setattr(
        simulation_api,
        "_check_simulation_launch_preflight",
        lambda *args: preflight.append(args) or (True, {}),
    )

    response = client.post("/api/simulation/start", json={"simulation_id": "sim-1"})

    assert response.status_code == 409
    assert_error(response.get_json(), "RUN_STATE_CONFLICT", 409, "QUERY_ONLY")
    assert preflight == []


def test_start_runner_state_race_is_typed_conflict(client, monkeypatch):
    def conflict(**_kwargs):
        raise SimulationStartStateConflict("terminal state won the start race")

    monkeypatch.setattr(simulation_api.SimulationRunner, "start_simulation", conflict)

    response = client.post("/api/simulation/start", json={"simulation_id": "sim-1"})

    assert response.status_code == 409
    payload = response.get_json()
    assert_error(payload, "RUN_STATE_CONFLICT", 409, "QUERY_ONLY")
    assert "terminal state won the start race" in payload["message"]
    assert client.saved == []


def test_start_internal_error_is_safe_and_structured(client, monkeypatch):
    def fail(**_kwargs):
        raise RuntimeError("D:/private/source.py secret-token")

    monkeypatch.setattr(simulation_api.SimulationRunner, "start_simulation", fail)

    response = client.post("/api/simulation/start", json={"simulation_id": "sim-1"})

    assert response.status_code == 500
    payload = response.get_json()
    assert_error(payload, "INTERNAL_ERROR", 500, "INCIDENT")
    assert "secret-token" not in response.get_data(as_text=True)
    assert "private" not in response.get_data(as_text=True)
    assert client.saved == []


def test_stop_success_returns_runner_state(client, monkeypatch):
    run_state = SimpleNamespace(
        to_dict=lambda: {"simulation_id": "sim-1", "runner_status": "stopped"}
    )
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "stop_simulation",
        lambda _simulation_id: run_state,
    )

    response = client.post("/api/simulation/stop", json={"simulation_id": "sim-1"})

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["success"] is True
    assert payload["data"]["runner_status"] == "stopped"
    assert UUID_PATTERN.fullmatch(payload["request_id"])
    assert client.saved == []


def test_stop_missing_run_is_typed_not_found(client, monkeypatch):
    def missing(_simulation_id):
        raise ValueError("模拟不存在: missing")

    monkeypatch.setattr(simulation_api.SimulationRunner, "stop_simulation", missing)

    response = client.post("/api/simulation/stop", json={"simulation_id": "missing"})

    assert response.status_code == 404
    assert_error(response.get_json(), "RUN_NOT_FOUND", 404, "NONE")
    assert client.saved == []


def test_stop_pending_uses_d4_http_200_contract(client, monkeypatch):
    def pending(_simulation_id):
        raise SimulationStopPending("still draining")

    monkeypatch.setattr(simulation_api.SimulationRunner, "stop_simulation", pending)

    response = client.post("/api/simulation/stop", json={"simulation_id": "sim-1"})

    assert response.status_code == 200
    payload = response.get_json()
    assert_error(payload, "STOP_PENDING", 200, "QUERY_ONLY")
    assert payload["pending"] is True
    assert payload["message"] == "still draining"
    assert client.state.status == SimulationStatus.READY
    assert client.saved == []


def test_stop_recovery_unknown_is_not_success_or_failed(client, monkeypatch):
    def unknown(_simulation_id):
        raise SimulationStopRecoveryUnknown("pid identity unavailable")

    monkeypatch.setattr(simulation_api.SimulationRunner, "stop_simulation", unknown)

    response = client.post("/api/simulation/stop", json={"simulation_id": "sim-1"})

    assert response.status_code == 200
    payload = response.get_json()
    assert_error(payload, "STOP_UNCONFIRMED", 200, "RECONCILE")
    assert payload["message"] == "pid identity unavailable"
    assert client.state.status == SimulationStatus.READY
    assert client.saved == []


def test_stop_state_conflict_is_typed_409(client, monkeypatch):
    def conflict(_simulation_id):
        raise SimulationStopStateConflict("terminal state has live process")

    monkeypatch.setattr(simulation_api.SimulationRunner, "stop_simulation", conflict)

    response = client.post("/api/simulation/stop", json={"simulation_id": "sim-1"})

    assert response.status_code == 409
    assert_error(response.get_json(), "RUN_STATE_CONFLICT", 409, "QUERY_ONLY")
    assert client.saved == []


def test_stop_termination_failure_is_business_error_without_state_overwrite(client, monkeypatch):
    def fail(_simulation_id):
        raise RuntimeError("termination failed")

    monkeypatch.setattr(simulation_api.SimulationRunner, "stop_simulation", fail)

    response = client.post("/api/simulation/stop", json={"simulation_id": "sim-1"})

    assert response.status_code == 200
    payload = response.get_json()
    assert_error(payload, "STOP_UNCONFIRMED", 200, "RECONCILE")
    assert payload["message"] == "termination failed"
    assert client.state.status == SimulationStatus.READY
    assert client.saved == []


def test_stop_internal_error_is_safe_and_does_not_mark_simulation_failed(client, monkeypatch):
    def fail(_simulation_id):
        raise OSError("secret private path")

    monkeypatch.setattr(simulation_api.SimulationRunner, "stop_simulation", fail)

    response = client.post("/api/simulation/stop", json={"simulation_id": "sim-1"})

    assert response.status_code == 500
    payload = response.get_json()
    assert_error(payload, "INTERNAL_ERROR", 500, "INCIDENT")
    assert "private" not in response.get_data(as_text=True)
    assert client.state.status == SimulationStatus.READY
    assert client.saved == []


@pytest.mark.parametrize("code", ["CLOSE_TIMEOUT", "CLOSE_UNCONFIRMED", "CLOSE_STATE_UNKNOWN"])
def test_close_failure_metadata_is_top_level(client, monkeypatch, code):
    command_id = "123e4567-e89b-42d3-a456-426614174000"
    monkeypatch.setattr(
        simulation_api.SimulationRunner,
        "close_simulation_env",
        lambda **kwargs: {
            "success": False,
            "code": code,
            "message": "close needs reconciliation",
            "retryable": False,
            "command_id": kwargs["command_id"],
            "environment_state": "UNKNOWN",
        },
    )

    response = client.post(
        "/api/simulation/close-env",
        json={"simulation_id": "sim-1", "command_id": command_id},
    )

    assert response.status_code == 200
    payload = response.get_json()
    expected = "CLOSE_UNCONFIRMED" if code == "CLOSE_STATE_UNKNOWN" else code
    assert_error(payload, expected, 200, "RECONCILE" if expected == "CLOSE_UNCONFIRMED" else "QUERY_ONLY")
    assert payload["message"] == "close needs reconciliation"
    assert payload["command_id"] == command_id
    assert payload["data"]["environment_state"] == "UNKNOWN"


def test_close_missing_environment_is_typed_not_found(client, monkeypatch):
    def missing(**_kwargs):
        raise ValueError("模拟不存在: missing")

    monkeypatch.setattr(simulation_api.SimulationRunner, "close_simulation_env", missing)

    response = client.post("/api/simulation/close-env", json={"simulation_id": "missing"})

    assert response.status_code == 404
    assert_error(response.get_json(), "SIMULATION_NOT_FOUND", 404, "NONE")
    assert client.saved == []


def test_close_unconfirmed_value_error_is_business_failure(client, monkeypatch):
    def unconfirmed(**_kwargs):
        raise ValueError("response evidence missing")

    monkeypatch.setattr(simulation_api.SimulationRunner, "close_simulation_env", unconfirmed)

    response = client.post("/api/simulation/close-env", json={"simulation_id": "sim-1"})

    assert response.status_code == 200
    assert_error(response.get_json(), "CLOSE_UNCONFIRMED", 200, "RECONCILE")
    assert client.saved == []
