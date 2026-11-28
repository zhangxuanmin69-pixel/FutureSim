import json
from pathlib import Path

import pytest

from app.services import simulation_ipc
from app.services.simulation_ipc import (
    CommandStatus,
    CommandType,
    IPCCommand,
    IPCCommandConflict,
    IPCResponse,
    IPCResponseConflict,
    SimulationIPCClient,
    atomic_write_json,
    compute_command_fingerprint,
)


VALID_ID = "123e4567-e89b-42d3-a456-426614174000"
OTHER_ID = "123e4567-e89b-42d3-b456-426614174001"


def write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def close_command(command_id=VALID_ID):
    return IPCCommand(
        command_id,
        CommandType.CLOSE_ENV,
        {},
        compute_command_fingerprint(CommandType.CLOSE_ENV, {}),
    )


def snapshot(root: Path):
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_atomic_write_replace_failure_preserves_original_and_removes_temp(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_bytes(b'{"status":"original"}')

    def fail_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(simulation_ipc.os, "replace", fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        atomic_write_json(str(target), {"status": "new"})

    assert target.read_bytes() == b'{"status":"original"}'
    assert list(tmp_path.glob(".*.tmp")) == []


def test_atomic_write_serialization_failure_preserves_original_and_removes_temp(tmp_path):
    target = tmp_path / "state.json"
    target.write_bytes(b'{"status":"original"}')

    with pytest.raises(TypeError):
        atomic_write_json(str(target), {"invalid": object()})

    assert target.read_bytes() == b'{"status":"original"}'
    assert list(tmp_path.glob(".*.tmp")) == []


def test_fingerprint_is_canonical_and_binds_nested_command_content():
    first = {"agent_id": 1, "options": {"b": 2, "a": 1}}
    reordered = {"options": {"a": 1, "b": 2}, "agent_id": 1}
    changed = {"agent_id": 1, "options": {"a": 1, "b": 3}}

    assert compute_command_fingerprint(CommandType.INTERVIEW, first) == compute_command_fingerprint(
        CommandType.INTERVIEW, reordered
    )
    assert compute_command_fingerprint(CommandType.INTERVIEW, first) != compute_command_fingerprint(
        CommandType.INTERVIEW, changed
    )
    assert compute_command_fingerprint(CommandType.INTERVIEW, first) != compute_command_fingerprint(
        CommandType.BATCH_INTERVIEW, first
    )


def test_duplicate_close_retry_only_reads_validated_evidence(tmp_path):
    command = close_command()
    response = IPCResponse(VALID_ID, CommandStatus.COMPLETED, result={"closed": True})
    write_json(tmp_path / "ipc_commands" / f"{VALID_ID}.json", command.to_dict())
    write_json(tmp_path / "ipc_responses" / f"{VALID_ID}.json", response.to_dict())
    before = snapshot(tmp_path)
    client = SimulationIPCClient(str(tmp_path))

    first = client.get_existing_response(VALID_ID)
    second = client.get_existing_response(VALID_ID)

    assert first == second
    assert second.command_id == VALID_ID
    assert second.status == CommandStatus.COMPLETED
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("corruption", ["command_json", "command_id", "fingerprint", "response_json", "response_id"])
def test_retry_rejects_corrupt_evidence_without_mutation(tmp_path, corruption):
    command = close_command()
    command_payload = command.to_dict()
    response_payload = IPCResponse(VALID_ID, CommandStatus.COMPLETED).to_dict()
    if corruption == "command_id":
        command_payload["command_id"] = OTHER_ID
    elif corruption == "fingerprint":
        command_payload["fingerprint"] = "0" * 64
    elif corruption == "response_id":
        response_payload["command_id"] = OTHER_ID
    command_path = tmp_path / "ipc_commands" / f"{VALID_ID}.json"
    response_path = tmp_path / "ipc_responses" / f"{VALID_ID}.json"
    command_path.parent.mkdir(parents=True)
    response_path.parent.mkdir(parents=True)
    command_path.write_text("{" if corruption == "command_json" else json.dumps(command_payload), encoding="utf-8")
    response_path.write_text("{" if corruption == "response_json" else json.dumps(response_payload), encoding="utf-8")
    before = snapshot(tmp_path)

    with pytest.raises((IPCCommandConflict, IPCResponseConflict)):
        SimulationIPCClient(str(tmp_path)).get_existing_response(VALID_ID)

    assert snapshot(tmp_path) == before
