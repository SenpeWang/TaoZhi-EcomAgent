"""调研多智能体并发协作总线：线程安全共享黑板、点对点/广播邮箱、共享工作区与联动取消信号。"""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from taozhi.config import resolve_runtime_dir
from taozhi.domain.agent.contracts import WorkspaceMode
from taozhi.domain.interfaces.agent_runtime import get_agent_runtime
from taozhi.domain.tool_context import MissionToolCache


@dataclass(frozen=True)
class AgentMessage:
    """多智能体协作消息信封（支持指定 task_id / 角色或 * 全组广播）。"""

    message_id: str
    sender: str
    recipient: str
    kind: str
    topic: str
    summary: str
    artifact_path: str = ""
    created_at: float = field(default_factory=time.time)


class LinkedCancelEvent:
    """复合取消事件：同时响应 Mission 全局取消信号与单子智能体中断事件。"""

    def __init__(
        self,
        *,
        subagent_event: threading.Event | None = None,
        mission_event: threading.Event | None = None,
        check_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._subagent_event = subagent_event or threading.Event()
        self._mission_event = mission_event
        self._check_fn = check_fn

    def is_set(self) -> bool:
        """任一取消来源触发时返回 True。"""
        if self._subagent_event.is_set():
            return True
        if self._mission_event is not None and self._mission_event.is_set():
            return True
        if self._check_fn is not None:
            try:
                if self._check_fn():
                    self._subagent_event.set()
                    return True
            except Exception:
                pass
        return False

    def set(self) -> None:
        """触发当前子智能体级中断事件。"""
        self._subagent_event.set()

    def clear(self) -> None:
        """重置子智能体本地中断位。"""
        self._subagent_event.clear()

    def wait(self, timeout: float | None = None) -> bool:
        """在给定超时窗口内轮询复合取消状态；timeout=None 时持续等待至取消触发。"""
        if self.is_set():
            return True
        if timeout is not None and timeout <= 0:
            return False
        deadline = None if timeout is None else (time.monotonic() + timeout)
        while True:
            if self.is_set():
                return True
            if deadline is None:
                wait_slice = 0.1
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                wait_slice = min(0.1, remaining)
            self._subagent_event.wait(timeout=wait_slice)


class MissionBus:
    """单次调研 Mission 内的线程安全并发协同总线（邮箱、共享工作区、工具去重缓存）。"""

    def __init__(self, *, mission_id: str, root_dir: Path | None = None) -> None:
        self.mission_id = str(mission_id or f"mission_{uuid.uuid4().hex[:8]}")
        self._lock = threading.RLock()
        self._messages: list[AgentMessage] = []
        self._artifacts: dict[str, Path] = {}
        self.tool_cache = MissionToolCache()
        base_root = (
            root_dir if root_dir is not None else (resolve_runtime_dir() / "research_workspaces")
        )
        self.workspace = get_agent_runtime().create_workspace(
            conversation_id=f"bus_{self.mission_id}",
            role="mission_shared",
            workspace_mode=WorkspaceMode.SHARE,
            root_dir=base_root,
        )

    @property
    def workspace_root(self) -> Path:
        """返回共享工作区根目录（artifacts 目录所在路径），供只读工件工具校验边界。"""
        return self.workspace.base_dir

    def post(
        self,
        *,
        sender: str,
        recipient: str = "*",
        kind: str = "note",
        topic: str = "",
        summary: str = "",
        artifact_path: str = "",
    ) -> AgentMessage:
        """发布一条结构化协作者笔记或发现到邮箱。"""
        msg = AgentMessage(
            message_id=f"msg_{uuid.uuid4().hex[:12]}",
            sender=str(sender or "anonymous"),
            recipient=str(recipient or "*"),
            kind=str(kind or "note"),
            topic=str(topic or "")[:120],
            summary=str(summary or "")[:600],
            artifact_path=str(artifact_path or ""),
        )
        with self._lock:
            self._messages.append(msg)
        return msg

    def read_inbox(self, recipient: str, *, role: str = "") -> list[AgentMessage]:
        """读取发往指定任务编号、角色或全局广播的协作消息。"""
        targets = {"*", str(recipient)}
        if role:
            targets.add(str(role))
        with self._lock:
            return [
                msg
                for msg in self._messages
                if msg.recipient in targets and msg.sender != recipient
            ]

    def write_shared_artifact(self, rel_path: str, content: str) -> Path:
        """写入线程安全的共享工作区工件并按 artifacts/<filename> 登记索引。"""
        clean_name = Path(rel_path).name
        if not clean_name:
            raise ValueError("共享工件文件名不能为空")
        rel_key = f"artifacts/{clean_name}"
        with self._lock:
            written = self.workspace.write_artifact(clean_name, content)
            self._artifacts[rel_key] = written
            return written

    def list_artifacts(self) -> list[str]:
        """列出当前 Mission 共享工作区内的所有工件相对路径。"""
        with self._lock:
            return sorted(self._artifacts)

    def peer_digest(
        self,
        *,
        exclude_sender: str = "",
        max_items: int = 8,
        max_chars: int = 1600,
    ) -> str:
        """生成同级子智能体协同发现紧凑摘要，供后续/并发智能体避免重复采集并交叉对照。"""
        with self._lock:
            relevant = [
                msg
                for msg in reversed(self._messages)
                if not exclude_sender or msg.sender != exclude_sender
            ][:max_items]
            lines: list[str] = []
            used = 0
            for msg in reversed(relevant):
                artifact_note = f" (工件: {msg.artifact_path})" if msg.artifact_path else ""
                line = f"- [{msg.sender} → {msg.recipient}][{msg.topic or msg.kind}] {msg.summary}{artifact_note}"
                if lines and used + len(line) + 1 > max_chars:
                    break
                lines.append(line)
                used += len(line) + 1
            return "\n".join(lines)

    def close(self) -> None:
        """释放工具去重缓存并清理共享工作区目录。"""
        self.tool_cache.clear()
        self.workspace.cleanup()
        try:
            shutil.rmtree(self.workspace.base_dir)
        except FileNotFoundError:
            pass
        except OSError:
            pass


__all__ = ["AgentMessage", "LinkedCancelEvent", "MissionBus"]
