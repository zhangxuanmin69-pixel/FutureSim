import hashlib
import json
from pathlib import Path

import pytest

from app.services.simulation_ipc import (
    CommandType,
    CommandStatus,
    IPCCommand,
    IPCResponse,
    IPCResponseConflict,
    SimulationIPCClient,
    SimulationIPCServer,
)


VALID_ID = "123e4567-e89b-42d3-a456-426614174000"
OTHER_ID = "123e4567-e89b-42d3-b456-426614174001"
INVALID_IDS = [
    "",
    "cid-retry",
    VALID_ID.upper(),
    "{" + VALID_ID + "}",
    "urn:uuid:" + VALID_ID,
    "123e4567-e89b-12d3-a456-426614174000",
    "123e4567-e89b-42d3-7456-426614174000",
    "../" + VALID_ID,
    VALID_ID + ".json",
    VALID_ID + ":stream",
    "CON",
    "NUL",
    VALID_ID + ".",
    VALID_ID + " ",
    VALID_ID + "\n",
    "１２３ｅ４５６７-e89b-42d3-a456-426614174000",
]


def fingerprint(command_type, args):
    payload = json.dumps(
        {"command_type": command_type, "args": args},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def command_payload(command_id=VALID_ID, command_type="close_env", args=None):
    args = {} if args is None else args
    return {
        "command_id": command_id,
        "command_type": command_type,
        "args": args,
        "fingerprint": fingerprint(command_type, args),
        "timestamp": "2026-11-28T00:00:00",
    }


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def tree_snapshot(root):
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("command_id", INVALID_IDS)
def test_client_rejects_invalid_command_id_without_creating_directories(tmp_path, command_id):
    simulation_dir = tmp_path / "simulation"
    client = SimulationIPCClient(str(simulation_dir))

    with pytest.raises(ValueError):
        client.send_command(CommandType.CLOSE_ENV, {}, timeout=0, command_id=command_id)

    assert not simulation_dir.exists()


def test_valid_command_is_written_with_fingerprint(tmp_path):
    simulation_dir = tmp_path / "simulation"
    client = SimulationIPCClient(str(simulation_dir))

    with pytest.raises(TimeoutError) as error:
        client.send_command(CommandType.CLOSE_ENV, {}, timeout=0, command_id=VALID_ID)

    assert error.value.command_id == VALID_ID
    command_file = simulation_dir / "ipc_commands" / f"{VALID_ID}.json"
    payload = json.loads(command_file.read_text(encoding="utf-8"))
    assert payload["command_id"] == VALID_ID
    assert payload["command_type"] == "close_env"
    assert payload["fingerprint"] == fingerprint("close_env", {})
    assert not list(simulation_dir.rglob("*.tmp"))


def test_ipc_command_rejects_invalid_id():
    with pytest.raises(ValueError):
        IPCCommand.from_dict(command_payload(command_id="../escape"))


def test_ipc_command_rejects_fingerprint_mismatch():
    payload = command_payload(args={"agent_id": 1})
    payload["fingerprint"] = fingerprint("close_env", {})

    with pytest.raises(ValueError):
        IPCCommand.from_dict(payload)


def test_server_ignores_noncanonical_command_filename(tmp_path):
    server = SimulationIPCServer(str(tmp_path))
    command_file = tmp_path / "ipc_commands" / "not-a-uuid.json"
    write_json(command_file, command_payload())
    before = tree_snapshot(tmp_path)

    assert server.poll_commands() is None
    assert tree_snapshot(tmp_path) == before


def test_server_rejects_command_id_and_stem_mismatch(tmp_path):
    server = SimulationIPCServer(str(tmp_path))
    command_file = tmp_path / "ipc_commands" / f"{VALID_ID}.json"
    write_json(command_file, command_payload(command_id=OTHER_ID))
    before = tree_snapshot(tmp_path)

    assert server.poll_commands() is None
    assert tree_snapshot(tmp_path) == before


def test_server_rejects_command_type_and_fingerprint_mismatch(tmp_path):
    server = SimulationIPCServer(str(tmp_path))
    payload = command_payload(command_type="interview", args={"agent_id": 1})
    payload["fingerprint"] = fingerprint("close_env", {})
    write_json(tmp_path / "ipc_commands" / f"{VALID_ID}.json", payload)

    assert server.poll_commands() is None


def test_server_response_preserves_command_evidence(tmp_path):
    server = SimulationIPCServer(str(tmp_path))
    write_json(tmp_path / "ipc_commands" / f"{VALID_ID}.json", command_payload())

    server.send_success(VALID_ID, {"closed": True})

    assert (tmp_path / "ipc_commands" / f"{VALID_ID}.json").is_file()
    assert (tmp_path / "ipc_responses" / f"{VALID_ID}.json").is_file()


def test_concurrent_duplicate_commands_publish_one_evidence_file(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    client = SimulationIPCClient(str(tmp_path))

    def send():
        try:
            return client.send_command(CommandType.CLOSE_ENV, {}, timeout=0, command_id=VALID_ID)
        except TimeoutError as error:
            assert error.command_id == VALID_ID
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: send(), range(2)))

    assert len(list((tmp_path / "ipc_commands").glob("*.json"))) == 1


def test_concurrent_conflicting_commands_cannot_overwrite_evidence(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    def send(result):
        try:
            SimulationIPCClient(str(tmp_path)).send_command(
                CommandType.CLOSE_ENV,
                {"result": result},
                timeout=0,
                command_id=VALID_ID,
            )
            return "ok"
        except TimeoutError:
            return "ok"
        except ValueError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [1, 2]))

    assert sorted(results) == ["conflict", "ok"]
    assert len(list((tmp_path / "ipc_commands").glob("*.json"))) == 1


def test_server_rejects_response_without_command_evidence(tmp_path):
    server = SimulationIPCServer(str(tmp_path))

    with pytest.raises(ValueError, match="command"):
        server.send_success(VALID_ID, {"closed": True})

    assert not (tmp_path / "ipc_responses" / f"{VALID_ID}.json").exists()


def test_server_does_not_overwrite_conflicting_response(tmp_path):
    server = SimulationIPCServer(str(tmp_path))
    write_json(tmp_path / "ipc_commands" / f"{VALID_ID}.json", command_payload())
    server.send_success(VALID_ID, {"closed": True})
    response_file = tmp_path / "ipc_responses" / f"{VALID_ID}.json"
    before = response_file.read_bytes()

    with pytest.raises(ValueError):
        server.send_success(VALID_ID, {"closed": False})

    assert response_file.read_bytes() == before


def test_server_accepts_identical_duplicate_response(tmp_path):
    server = SimulationIPCServer(str(tmp_path))
    write_json(tmp_path / "ipc_commands" / f"{VALID_ID}.json", command_payload())
    server.send_success(VALID_ID, {"closed": True})
    response_file = tmp_path / "ipc_responses" / f"{VALID_ID}.json"
    before = response_file.read_bytes()

    server.send_success(VALID_ID, {"closed": True})

    assert response_file.read_bytes() == before


def test_client_preserves_received_command_and_response(tmp_path):
    write_json(tmp_path / "ipc_commands" / f"{VALID_ID}.json", command_payload())
    write_json(
        tmp_path / "ipc_responses" / f"{VALID_ID}.json",
        IPCResponse(VALID_ID, CommandStatus.COMPLETED, result={"closed": True}).to_dict(),
    )
    before = tree_snapshot(tmp_path)
    client = SimulationIPCClient(str(tmp_path))

    response = client.send_command(CommandType.CLOSE_ENV, {}, timeout=0, command_id=VALID_ID)

    assert response.command_id == VALID_ID
    assert tree_snapshot(tmp_path) == before


def test_client_rejects_response_identity_mismatch_without_deleting_evidence(tmp_path):
    write_json(tmp_path / "ipc_commands" / f"{VALID_ID}.json", command_payload())
    write_json(
        tmp_path / "ipc_responses" / f"{VALID_ID}.json",
        IPCResponse(OTHER_ID, CommandStatus.COMPLETED).to_dict(),
    )
    before = tree_snapshot(tmp_path)
    client = SimulationIPCClient(str(tmp_path))

    with pytest.raises(ValueError):
        client.send_command(CommandType.CLOSE_ENV, {}, timeout=0, command_id=VALID_ID)

    assert tree_snapshot(tmp_path) == before


def test_client_rejects_conflicting_duplicate_command(tmp_path):
    write_json(
        tmp_path / "ipc_commands" / f"{VALID_ID}.json",
        command_payload(command_type="interview", args={"agent_id": 1}),
    )
    before = tree_snapshot(tmp_path)
    client = SimulationIPCClient(str(tmp_path))

    with pytest.raises(ValueError):
        client.send_command(CommandType.CLOSE_ENV, {}, timeout=0, command_id=VALID_ID)

    assert tree_snapshot(tmp_path) == before


def test_client_rejects_conflicting_duplicate_command_even_when_response_exists(tmp_path):
    write_json(
        tmp_path / "ipc_commands" / f"{VALID_ID}.json",
        command_payload(command_type="interview", args={"agent_id": 1}),
    )
    write_json(
        tmp_path / "ipc_responses" / f"{VALID_ID}.json",
        IPCResponse(VALID_ID, CommandStatus.COMPLETED).to_dict(),
    )
    before = tree_snapshot(tmp_path)
    client = SimulationIPCClient(str(tmp_path))

    with pytest.raises(ValueError):
        client.send_command(CommandType.CLOSE_ENV, {}, timeout=0, command_id=VALID_ID)

    assert tree_snapshot(tmp_path) == before


def test_client_rejects_response_without_command_evidence(tmp_path):
    write_json(
        tmp_path / "ipc_responses" / f"{VALID_ID}.json",
        IPCResponse(VALID_ID, CommandStatus.COMPLETED).to_dict(),
    )
    before = tree_snapshot(tmp_path)

    with pytest.raises(IPCResponseConflict):
        SimulationIPCClient(str(tmp_path)).get_existing_response(VALID_ID)

    assert tree_snapshot(tmp_path) == before


@pytest.mark.parametrize("payload", [[], None, "alive", 1, True, {}])
def test_check_env_alive_rejects_non_object_or_missing_status(tmp_path, payload):
    write_json(tmp_path / "env_status.json", payload)

    assert SimulationIPCClient(str(tmp_path)).check_env_alive() is False


def test_server_rejects_invalid_response_id_without_side_effects(tmp_path):
    server = SimulationIPCServer(str(tmp_path))
    before = tree_snapshot(tmp_path)

    with pytest.raises(ValueError):
        server.send_success("../escape", {"closed": True})

    assert tree_snapshot(tmp_path) == before


@pytest.mark.parametrize("terminal_status", ["closed", "failed"])
def test_server_does_not_overwrite_terminal_environment_status(tmp_path, terminal_status):
    write_json(tmp_path / "env_status.json", {"status": terminal_status, "timestamp": "original"})
    before = (tmp_path / "env_status.json").read_bytes()
    server = SimulationIPCServer(str(tmp_path))

    with pytest.raises(RuntimeError):
        server.start()

    assert (tmp_path / "env_status.json").read_bytes() == before


@pytest.mark.parametrize("payload", [[], None, "alive", 1, True])
def test_server_rejects_non_object_environment_status_without_side_effects(tmp_path, payload):
    status_file = tmp_path / "env_status.json"
    write_json(status_file, payload)
    before = status_file.read_bytes()
    server = SimulationIPCServer(str(tmp_path))

    with pytest.raises(RuntimeError, match="existing environment status is invalid"):
        server.start()

    assert status_file.read_bytes() == before


def test_environment_details_cannot_override_authoritative_status(tmp_path):
    server = SimulationIPCServer(str(tmp_path))

    server.update_env_status(
        "closed",
        {"status": "alive", "timestamp": "forged", "platform_states": {"twitter": "closed"}},
    )

    payload = json.loads((tmp_path / "env_status.json").read_text(encoding="utf-8"))
    assert payload["status"] == "closed"
    assert payload["timestamp"] != "forged"
    assert payload["platform_states"] == {"twitter": "closed"}
