"""
模拟IPC通信模块
用于Flask后端和模拟脚本之间的进程间通信

通过文件系统实现简单的命令/响应模式：
1. Flask写入命令到 commands/ 目录
2. 模拟脚本轮询命令目录，执行命令并写入响应到 responses/ 目录
3. Flask轮询响应目录获取结果
"""

import os
import json
import time
import uuid
import hashlib
import math
import re
import tempfile
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from ..utils.logger import get_logger

logger = get_logger('mirofish.simulation_ipc')

_COMMAND_ID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
_TERMINAL_ENV_STATUSES = {"closed", "failed"}


class IPCCommandConflict(ValueError):
    """The same command ID was reused with different command content."""


class IPCResponseConflict(ValueError):
    """An existing response does not match the command or conflicts with a new result."""


def validate_command_id(command_id: str) -> str:
    if not isinstance(command_id, str) or not _COMMAND_ID_PATTERN.fullmatch(command_id):
        raise ValueError("command_id must be a canonical lowercase UUIDv4")
    return command_id


def compute_command_fingerprint(command_type: "CommandType", args: Dict[str, Any]) -> str:
    if not isinstance(command_type, CommandType):
        raise ValueError("command_type must be a CommandType")
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    try:
        payload = json.dumps(
            {"command_type": command_type.value, "args": args},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ValueError("command args must be JSON serializable") from error
    return hashlib.sha256(payload).hexdigest()


def _validate_timeout(timeout: float) -> None:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise ValueError("timeout must be a finite non-negative number")
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("timeout must be a finite non-negative number")


def atomic_write_json(path: str, payload: Dict[str, Any]) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.",
        suffix=".tmp",
        dir=directory,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)
    except Exception:
        try:
            os.remove(temporary_path)
        except OSError:
            pass
        raise


def atomic_write_json_once(path: str, payload: Dict[str, Any]) -> bool:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.",
        suffix=".tmp",
        dir=directory,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        try:
            os.link(temporary_path, path)
        except FileExistsError:
            return False
        return True
    finally:
        try:
            os.remove(temporary_path)
        except OSError:
            pass


class CommandType(str, Enum):
    """命令类型"""
    INTERVIEW = "interview"           # 单个Agent采访
    BATCH_INTERVIEW = "batch_interview"  # 批量采访
    CLOSE_ENV = "close_env"           # 关闭环境


class CommandStatus(str, Enum):
    """命令状态"""
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class IPCCommand:
    """IPC命令"""
    command_id: str
    command_type: CommandType
    args: Dict[str, Any]
    fingerprint: str
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "command_id": self.command_id,
            "command_type": self.command_type.value,
            "args": self.args,
            "fingerprint": self.fingerprint,
            "timestamp": self.timestamp
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'IPCCommand':
        if not isinstance(data, dict):
            raise ValueError("IPC command must be an object")
        command_id = validate_command_id(data["command_id"])
        command_type = CommandType(data["command_type"])
        args = data.get("args", {})
        expected_fingerprint = compute_command_fingerprint(command_type, args)
        fingerprint = data.get("fingerprint")
        if fingerprint != expected_fingerprint:
            raise ValueError("IPC command fingerprint mismatch")
        return cls(
            command_id=command_id,
            command_type=command_type,
            args=args,
            fingerprint=fingerprint,
            timestamp=data.get("timestamp", datetime.now().isoformat())
        )


@dataclass
class IPCResponse:
    """IPC响应"""
    command_id: str
    status: CommandStatus
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "command_id": self.command_id,
            "status": self.status.value,
            "result": self.result,
            "error": self.error,
            "timestamp": self.timestamp
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'IPCResponse':
        if not isinstance(data, dict):
            raise ValueError("IPC response must be an object")
        return cls(
            command_id=validate_command_id(data["command_id"]),
            status=CommandStatus(data["status"]),
            result=data.get("result"),
            error=data.get("error"),
            timestamp=data.get("timestamp", datetime.now().isoformat())
        )


class SimulationIPCClient:
    """
    模拟IPC客户端（Flask端使用）
    
    用于向模拟进程发送命令并等待响应
    """
    
    def __init__(self, simulation_dir: str):
        """
        初始化IPC客户端
        
        Args:
            simulation_dir: 模拟数据目录
        """
        self.simulation_dir = simulation_dir
        self.commands_dir = os.path.join(simulation_dir, "ipc_commands")
        self.responses_dir = os.path.join(simulation_dir, "ipc_responses")
        self.last_command_id: Optional[str] = None
    
    def get_existing_response(self, command_id: str) -> Optional[IPCResponse]:
        """Read validated response evidence without creating or deleting files."""
        command_id = validate_command_id(command_id)
        command_file = os.path.join(self.commands_dir, f"{command_id}.json")
        response_file = os.path.join(self.responses_dir, f"{command_id}.json")
        if not os.path.exists(command_file):
            if os.path.exists(response_file):
                raise IPCResponseConflict("existing IPC response has no command evidence")
            return None
        try:
            with open(command_file, 'r', encoding='utf-8') as f:
                command = IPCCommand.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
            raise IPCCommandConflict("existing IPC command is invalid") from error
        if command.command_id != command_id:
            raise IPCCommandConflict("IPC command command_id mismatch")
        if not os.path.exists(response_file):
            return None
        try:
            with open(response_file, 'r', encoding='utf-8') as f:
                response = IPCResponse.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
            raise IPCResponseConflict("existing IPC response is invalid") from error
        if response.command_id != command_id:
            raise IPCResponseConflict("IPC response command_id mismatch")
        return response

    def send_command(
        self,
        command_type: CommandType,
        args: Dict[str, Any],
        timeout: float = 60.0,
        poll_interval: float = 0.5,
        command_id: Optional[str] = None
    ) -> IPCResponse:
        """
        发送命令并等待响应
        
        Args:
            command_type: 命令类型
            args: 命令参数
            timeout: 超时时间（秒）
            poll_interval: 轮询间隔（秒）
            command_id: 可选，复用已有命令ID进行幂等重试
            
        Returns:
            IPCResponse
            
        Raises:
            TimeoutError: 等待响应超时；异常对象携带 command_id，命令文件保留以便重试
        """
        if command_id is None:
            command_id = str(uuid.uuid4())
        command_id = validate_command_id(command_id)
        _validate_timeout(timeout)
        if isinstance(poll_interval, bool) or not isinstance(poll_interval, (int, float)):
            raise ValueError("poll_interval must be a finite non-negative number")
        if not math.isfinite(poll_interval) or poll_interval < 0:
            raise ValueError("poll_interval must be a finite non-negative number")
        fingerprint = compute_command_fingerprint(command_type, args)
        self.last_command_id = command_id
        command = IPCCommand(
            command_id=command_id,
            command_type=command_type,
            args=args,
            fingerprint=fingerprint,
        )
        
        command_file = os.path.join(self.commands_dir, f"{command_id}.json")
        response_file = os.path.join(self.responses_dir, f"{command_id}.json")

        if not os.path.exists(command_file) and os.path.exists(response_file):
            raise IPCResponseConflict("existing IPC response has no command evidence")
        created = atomic_write_json_once(command_file, command.to_dict())
        if not created:
            try:
                with open(command_file, 'r', encoding='utf-8') as f:
                    existing = IPCCommand.from_dict(json.load(f))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
                raise IPCCommandConflict("existing IPC command is invalid") from error
            if existing.command_id != command_id:
                raise IPCCommandConflict("IPC command command_id mismatch")
            if existing.command_type != command_type or existing.fingerprint != fingerprint:
                raise IPCCommandConflict("IPC command content mismatch")
            logger.info(f"复用已有IPC命令文件: command_id={command_id}")
        else:
            logger.info(f"发送IPC命令: {command_type.value}, command_id={command_id}")

        if os.path.exists(response_file):
            try:
                with open(response_file, 'r', encoding='utf-8') as f:
                    response = IPCResponse.from_dict(json.load(f))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
                raise IPCResponseConflict("existing IPC response is invalid") from error
            if response.command_id != command_id:
                raise IPCResponseConflict("IPC response command_id mismatch")
            logger.info(f"收到IPC响应(重试): command_id={command_id}, status={response.status.value}")
            return response

        start_time = time.time()
        
        while time.time() - start_time < timeout:
            if os.path.exists(response_file):
                try:
                    with open(response_file, 'r', encoding='utf-8') as f:
                        response = IPCResponse.from_dict(json.load(f))
                except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
                    raise IPCResponseConflict("IPC response is invalid") from error
                if response.command_id != command_id:
                    raise IPCResponseConflict("IPC response command_id mismatch")
                logger.info(f"收到IPC响应: command_id={command_id}, status={response.status.value}")
                return response
            
            time.sleep(poll_interval)
        
        # 超时：保留命令文件，调用方可凭 command_id 安全重试
        logger.error(f"等待IPC响应超时: command_id={command_id}")
        
        timeout_error = TimeoutError(f"等待命令响应超时 ({timeout}秒)")
        timeout_error.command_id = command_id
        raise timeout_error
    
    def send_interview(
        self,
        agent_id: int,
        prompt: str,
        platform: str = None,
        timeout: float = 60.0
    ) -> IPCResponse:
        """
        发送单个Agent采访命令
        
        Args:
            agent_id: Agent ID
            prompt: 采访问题
            platform: 指定平台（可选）
                - "twitter": 只采访Twitter平台
                - "reddit": 只采访Reddit平台  
                - None: 双平台模拟时同时采访两个平台，单平台模拟时采访该平台
            timeout: 超时时间
            
        Returns:
            IPCResponse，result字段包含采访结果
        """
        args = {
            "agent_id": agent_id,
            "prompt": prompt
        }
        if platform:
            args["platform"] = platform
            
        return self.send_command(
            command_type=CommandType.INTERVIEW,
            args=args,
            timeout=timeout
        )
    
    def send_batch_interview(
        self,
        interviews: List[Dict[str, Any]],
        platform: str = None,
        timeout: float = 120.0
    ) -> IPCResponse:
        """
        发送批量采访命令
        
        Args:
            interviews: 采访列表，每个元素包含 {"agent_id": int, "prompt": str, "platform": str(可选)}
            platform: 默认平台（可选，会被每个采访项的platform覆盖）
                - "twitter": 默认只采访Twitter平台
                - "reddit": 默认只采访Reddit平台
                - None: 双平台模拟时每个Agent同时采访两个平台
            timeout: 超时时间
            
        Returns:
            IPCResponse，result字段包含所有采访结果
        """
        args = {"interviews": interviews}
        if platform:
            args["platform"] = platform
            
        return self.send_command(
            command_type=CommandType.BATCH_INTERVIEW,
            args=args,
            timeout=timeout
        )
    
    def send_close_env(
        self,
        timeout: float = 30.0,
        command_id: Optional[str] = None
    ) -> IPCResponse:
        """
        发送关闭环境命令
        
        Args:
            timeout: 超时时间
            command_id: 可选，重试时复用同一命令ID
            
        Returns:
            IPCResponse
        """
        return self.send_command(
            command_type=CommandType.CLOSE_ENV,
            args={},
            timeout=timeout,
            command_id=command_id
        )
    
    def check_env_alive(self) -> bool:
        """
        检查模拟环境是否存活
        
        通过检查 env_status.json 文件来判断
        """
        status_file = os.path.join(self.simulation_dir, "env_status.json")
        if not os.path.exists(status_file):
            return False
        
        try:
            with open(status_file, 'r', encoding='utf-8') as f:
                status = json.load(f)
            return isinstance(status, dict) and status.get("status") == "alive"
        except (json.JSONDecodeError, OSError):
            return False


class SimulationIPCServer:
    """
    模拟IPC服务器（模拟脚本端使用）
    
    轮询命令目录，执行命令并返回响应
    """
    
    def __init__(self, simulation_dir: str):
        """
        初始化IPC服务器
        
        Args:
            simulation_dir: 模拟数据目录
        """
        self.simulation_dir = simulation_dir
        self.commands_dir = os.path.join(simulation_dir, "ipc_commands")
        self.responses_dir = os.path.join(simulation_dir, "ipc_responses")
        self._running = False
    
    def start(self):
        """标记服务器为运行状态"""
        self.update_env_status("alive")
        self._running = True
    
    def stop(self):
        """标记服务器为停止状态"""
        self._running = False
        self.update_env_status("stopped")
    
    def update_env_status(self, status: str, details: Optional[Dict[str, Any]] = None):
        """更新环境状态文件"""
        status_file = os.path.join(self.simulation_dir, "env_status.json")
        if os.path.exists(status_file):
            try:
                with open(status_file, 'r', encoding='utf-8') as f:
                    current = json.load(f)
            except (json.JSONDecodeError, OSError) as error:
                raise RuntimeError("existing environment status is invalid") from error
            if not isinstance(current, dict):
                raise RuntimeError("existing environment status is invalid")
            if current.get("status") in _TERMINAL_ENV_STATUSES:
                raise RuntimeError("environment terminal status cannot be overwritten")
        payload = dict(details or {})
        payload["status"] = status
        payload["timestamp"] = datetime.now().isoformat()
        atomic_write_json(status_file, payload)
    
    def poll_commands(self) -> Optional[IPCCommand]:
        """
        轮询命令目录，返回第一个待处理的命令
        
        Returns:
            IPCCommand 或 None
        """
        if not os.path.exists(self.commands_dir):
            return None
        
        # 按时间排序获取命令文件
        command_files = []
        for filename in os.listdir(self.commands_dir):
            if not filename.endswith('.json'):
                continue
            try:
                command_id = validate_command_id(filename[:-5])
            except ValueError:
                continue
            if os.path.exists(os.path.join(self.responses_dir, f"{command_id}.json")):
                continue
            filepath = os.path.join(self.commands_dir, filename)
            command_files.append((filepath, os.path.getmtime(filepath)))
        
        command_files.sort(key=lambda x: x[1])
        
        for filepath, _ in command_files:
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                command = IPCCommand.from_dict(data)
                if command.command_id != os.path.basename(filepath)[:-5]:
                    raise ValueError("IPC command filename and payload command_id mismatch")
                return command
            except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as e:
                logger.warning(f"读取命令文件失败: {filepath}, {e}")
                continue
        
        return None
    
    def send_response(self, response: IPCResponse):
        """
        发送响应
        
        Args:
            response: IPC响应
        """
        command_id = validate_command_id(response.command_id)
        command_file = os.path.join(self.commands_dir, f"{command_id}.json")
        try:
            with open(command_file, 'r', encoding='utf-8') as f:
                command = IPCCommand.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
            raise IPCResponseConflict("IPC response requires valid command evidence") from error
        if command.command_id != command_id:
            raise IPCResponseConflict("IPC response command evidence identity mismatch")

        response_file = os.path.join(self.responses_dir, f"{command_id}.json")
        payload = response.to_dict()
        if atomic_write_json_once(response_file, payload):
            return
        try:
            with open(response_file, 'r', encoding='utf-8') as f:
                existing = IPCResponse.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
            raise IPCResponseConflict("existing IPC response is invalid") from error
        existing_payload = existing.to_dict()
        if existing.command_id != command_id or {
            key: value for key, value in existing_payload.items() if key != "timestamp"
        } != {
            key: value for key, value in payload.items() if key != "timestamp"
        }:
            raise IPCResponseConflict("IPC response content mismatch")
    
    def send_success(self, command_id: str, result: Dict[str, Any]):
        """发送成功响应"""
        self.send_response(IPCResponse(
            command_id=command_id,
            status=CommandStatus.COMPLETED,
            result=result
        ))
    
    def send_error(self, command_id: str, error: str):
        """发送错误响应"""
        self.send_response(IPCResponse(
            command_id=command_id,
            status=CommandStatus.FAILED,
            error=error
        ))
