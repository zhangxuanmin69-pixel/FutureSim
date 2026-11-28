import ast
import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from app.services.simulation_ipc import (
    IPCCommand,
    IPCResponse,
    SimulationIPCServer,
    CommandStatus as IPCCommandStatus,
    CommandType as SharedCommandType,
    atomic_write_json,
    compute_command_fingerprint,
)


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


class ScriptCommandType:
    INTERVIEW = "interview"
    BATCH_INTERVIEW = "batch_interview"
    CLOSE_ENV = "close_env"


class FakeEnv:
    def __init__(self, error: Exception = None):
        self.error = error
        self.close_calls = 0

    async def close(self):
        self.close_calls += 1
        if self.error is not None:
            raise self.error


def load_handler(script_name: str, class_name: str):
    source = (SCRIPTS_DIR / script_name).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=script_name)
    selected = [
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and node.name in {class_name, "CommandType"}
    ]
    namespace = {
        "Any": Any,
        "Dict": Dict,
        "List": List,
        "Optional": Optional,
        "asyncio": asyncio,
        "os": os,
        "ENV_STATUS_FILE": "env_status.json",
        "CommandType": ScriptCommandType,
        "IPCCommandStatus": IPCCommandStatus,
        "IPCResponse": IPCResponse,
        "SimulationIPCServer": SimulationIPCServer,
    }
    exec(compile(ast.Module(body=selected, type_ignores=[]), script_name, "exec"), namespace)
    return namespace[class_name]


def write_close_command(simulation_dir: Path) -> str:
    command_id = str(uuid.uuid4())
    command = IPCCommand(
        command_id=command_id,
        command_type=SharedCommandType.CLOSE_ENV,
        args={},
        fingerprint=compute_command_fingerprint(SharedCommandType.CLOSE_ENV, {}),
    )
    atomic_write_json(str(simulation_dir / "ipc_commands" / f"{command_id}.json"), command.to_dict())
    return command_id


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("script_name", ["run_twitter_simulation.py", "run_reddit_simulation.py"])
def test_single_platform_close_publishes_fact_before_completed_response(tmp_path, script_name):
    handler_type = load_handler(script_name, "IPCHandler")
    env = FakeEnv()
    handler = handler_type(str(tmp_path), env, None)
    handler.update_status("alive")
    command_id = write_close_command(tmp_path)

    assert asyncio.run(handler.process_commands()) is False
    assert env.close_calls == 1
    assert read_json(tmp_path / "env_status.json")["status"] == "closed"
    response = read_json(tmp_path / "ipc_responses" / f"{command_id}.json")
    assert response["status"] == "completed"
    assert response["result"]["environment_state"] == "CLOSED"
    assert asyncio.run(handler.close_environment()) is True
    assert env.close_calls == 1


@pytest.mark.parametrize("script_name", ["run_twitter_simulation.py", "run_reddit_simulation.py"])
def test_single_platform_close_failure_does_not_publish_success_or_double_close(tmp_path, script_name):
    handler_type = load_handler(script_name, "IPCHandler")
    env = FakeEnv(RuntimeError("close failed"))
    handler = handler_type(str(tmp_path), env, None)
    handler.update_status("alive")
    command_id = write_close_command(tmp_path)

    assert asyncio.run(handler.process_commands()) is True
    assert env.close_calls == 1
    assert read_json(tmp_path / "env_status.json")["status"] == "unknown"
    response = read_json(tmp_path / "ipc_responses" / f"{command_id}.json")
    assert response["status"] == "failed"
    assert response["error"] == "环境关闭未确认"
    assert asyncio.run(handler.close_environment()) is False
    assert env.close_calls == 1


@pytest.mark.parametrize("script_name", ["run_twitter_simulation.py", "run_reddit_simulation.py"])
def test_single_platform_status_write_failure_never_reports_closed(tmp_path, script_name):
    handler_type = load_handler(script_name, "IPCHandler")
    env = FakeEnv()
    handler = handler_type(str(tmp_path), env, None)
    handler.update_status("alive")
    command_id = write_close_command(tmp_path)

    def fail_status(_status):
        raise OSError("status persistence failed")

    handler.update_status = fail_status

    assert asyncio.run(handler.process_commands()) is True
    assert env.close_calls == 1
    assert handler.close_confirmed is False
    assert handler.environment_closed is True
    assert read_json(tmp_path / "env_status.json")["status"] == "alive"
    response = read_json(tmp_path / "ipc_responses" / f"{command_id}.json")
    assert response["status"] == "failed"
    assert asyncio.run(handler.close_environment()) is False
    assert env.close_calls == 1


def test_parallel_status_write_failure_never_reports_closed(tmp_path):
    handler_type = load_handler("run_parallel_simulation.py", "ParallelIPCHandler")
    twitter_env = FakeEnv()
    reddit_env = FakeEnv()
    handler = handler_type(str(tmp_path), twitter_env=twitter_env, reddit_env=reddit_env)
    handler.update_status("alive")
    command_id = write_close_command(tmp_path)

    def fail_status(_status, _details=None):
        raise OSError("status persistence failed")

    handler.update_status = fail_status

    assert asyncio.run(handler.process_commands()) is True
    assert twitter_env.close_calls == 1
    assert reddit_env.close_calls == 1
    assert handler.close_confirmed is False
    assert read_json(tmp_path / "env_status.json")["status"] == "alive"
    response = read_json(tmp_path / "ipc_responses" / f"{command_id}.json")
    assert response["status"] == "failed"
    assert asyncio.run(handler.close_environment()) is False
    assert twitter_env.close_calls == 1
    assert reddit_env.close_calls == 1


@pytest.mark.parametrize("failing_platform", ["twitter", "reddit"])
def test_parallel_close_attempts_both_platforms_after_one_failure(tmp_path, failing_platform):
    handler_type = load_handler("run_parallel_simulation.py", "ParallelIPCHandler")
    twitter_env = FakeEnv(RuntimeError("twitter close failed") if failing_platform == "twitter" else None)
    reddit_env = FakeEnv(RuntimeError("reddit close failed") if failing_platform == "reddit" else None)
    handler = handler_type(
        str(tmp_path),
        twitter_env=twitter_env,
        reddit_env=reddit_env,
    )
    handler.update_status("alive")
    command_id = write_close_command(tmp_path)

    assert asyncio.run(handler.process_commands()) is True
    assert twitter_env.close_calls == 1
    assert reddit_env.close_calls == 1
    status = read_json(tmp_path / "env_status.json")
    assert status["status"] == "unknown"
    assert status["platform_states"][failing_platform] == "failed"
    successful_platform = "reddit" if failing_platform == "twitter" else "twitter"
    assert status["platform_states"][successful_platform] == "closed"
    response = read_json(tmp_path / "ipc_responses" / f"{command_id}.json")
    assert response["status"] == "failed"
    assert asyncio.run(handler.close_environment()) is False
    assert twitter_env.close_calls == 1
    assert reddit_env.close_calls == 1


def test_parallel_close_success_publishes_closed_once(tmp_path):
    handler_type = load_handler("run_parallel_simulation.py", "ParallelIPCHandler")
    twitter_env = FakeEnv()
    reddit_env = FakeEnv()
    handler = handler_type(
        str(tmp_path),
        twitter_env=twitter_env,
        reddit_env=reddit_env,
    )
    handler.update_status("alive")
    command_id = write_close_command(tmp_path)

    assert asyncio.run(handler.process_commands()) is False
    assert read_json(tmp_path / "env_status.json")["status"] == "closed"
    assert read_json(tmp_path / "ipc_responses" / f"{command_id}.json")["status"] == "completed"
    assert asyncio.run(handler.close_environment()) is True
    assert twitter_env.close_calls == 1
    assert reddit_env.close_calls == 1
