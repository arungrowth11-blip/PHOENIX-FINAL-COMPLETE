"""Scoped PHOENIX task orchestrator primitives.

The runner is opt-in and is never launched by import. It rejects protected
paths, validates task scope, records evidence and defaults repair to disabled.
It does not implement deployment, trading or automatic Git publication.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import uuid
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Iterable


BUILTIN_PROTECTED = (
    Path("/home/ubuntu/power-crypto-bot"),
    Path("/home/ubuntu/ManusBot"),
)


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PASSED = "PASSED"
    BLOCKED = "BLOCKED"


@dataclass
class Task:
    task_id: str
    description: str
    authorized_files: list[str]
    status: TaskStatus = TaskStatus.PENDING


@dataclass(frozen=True)
class TaskResult:
    task_id: str
    status: TaskStatus
    output: str
    session_id: str | None
    return_code: int
    error: str | None = None


@dataclass(frozen=True)
class GateEvidence:
    name: str
    passed: bool
    return_code: int
    stdout: str
    stderr: str


class ScopeViolationError(RuntimeError):
    pass


class OrchestratorConfig:
    def __init__(self, config_path: Path) -> None:
        raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
        repo = raw.get("repository")
        if not isinstance(repo, str) or not repo.strip():
            raise ValueError("Configured repository must be a non-empty path")
        self.repository_path = Path(repo).expanduser().resolve()
        for protected in BUILTIN_PROTECTED:
            if self.repository_path == protected or protected in self.repository_path.parents:
                raise ValueError("Configured repository is under a protected path")

        paths = raw.get("production_protected", [])
        if not isinstance(paths, list) or not all(isinstance(x, str) for x in paths):
            raise ValueError("production_protected must be a list of paths")
        self.protected_paths = tuple(Path(x).expanduser().resolve() for x in paths)
        execution = raw.get("execution", {})
        if not isinstance(execution, dict):
            raise ValueError("execution must be an object")
        attempts = execution.get("max_repair_attempts_per_task")
        if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 0:
            raise ValueError("max_repair_attempts_per_task must be a non-negative integer")
        self.max_repair_attempts = attempts
        self.command_timeout = self._positive_timeout(execution.get("command_timeout_seconds", 900))
        self.agent_timeout = self._positive_timeout(execution.get("agent_timeout_seconds", 900))
        self.paper_only = execution.get("paper_only", True) is True
        self.live_orders = execution.get("live_orders", False) is True
        if self.live_orders or not self.paper_only:
            raise ValueError("orchestrator is restricted to paper-only operation")

    @staticmethod
    def _positive_timeout(value: Any) -> int:
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError("timeouts must be positive integers")
        return value


class Orchestrator:
    def __init__(self, config: OrchestratorConfig) -> None:
        self.config = config
        self.run_id = uuid.uuid4().hex[:16]
        self.tasks: dict[str, Task] = {}
        self.state_dir = self.config.repository_path / ".phoenix" / "orchestrator" / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def _is_protected(self, path: Path) -> bool:
        resolved = path.expanduser().resolve()
        return any(
            resolved == root or root in resolved.parents
            for root in (*BUILTIN_PROTECTED, *self.config.protected_paths)
        )

    def _resolve_task_path(self, item: str | Path) -> Path:
        path = Path(item).expanduser()
        resolved = path.resolve() if path.is_absolute() else (self.config.repository_path / path).resolve()
        if self._is_protected(resolved):
            raise ScopeViolationError(f"path is under a protected path: {resolved}")
        if resolved != self.config.repository_path and self.config.repository_path not in resolved.parents:
            raise ScopeViolationError(f"path is outside configured repository: {resolved}")
        return resolved

    def _get_all_repository_files(self) -> list[Path]:
        excluded = {".git", ".venv", "venv", "__pycache__", "node_modules"}
        result: list[Path] = []
        if not self.config.repository_path.exists():
            return result
        for path in self.config.repository_path.rglob("*"):
            if any(part in excluded for part in path.parts) or not path.is_file() or path.is_symlink():
                continue
            if self.state_dir in path.parents:
                continue
            result.append(path.resolve())
        return result

    def _get_file_snapshot(self, files: Iterable[str | Path]) -> dict[str, str]:
        snapshot: dict[str, str] = {}
        for item in files:
            path = Path(item).expanduser()
            resolved = path.resolve() if path.is_absolute() else (self.config.repository_path / path).resolve()
            if self._is_protected(resolved):
                raise ScopeViolationError(f"path is under a protected path: {resolved}")
            if resolved.is_file():
                snapshot[str(resolved)] = hashlib.sha256(resolved.read_bytes()).hexdigest()
            else:
                snapshot[str(resolved)] = "MISSING"
        return snapshot

    @staticmethod
    def _detect_changes_between_snapshots(
        before: dict[str, str], after: dict[str, str]
    ) -> list[Path]:
        changed = [
            Path(name)
            for name in sorted(set(before) | set(after))
            if before.get(name) != after.get(name)
        ]
        return changed

    def _validate_scope(
        self,
        before: dict[str, str],
        after: dict[str, str],
        task: Task,
    ) -> None:
        authorised = {str(self._resolve_task_path(name)) for name in task.authorized_files}
        for changed in self._detect_changes_between_snapshots(before, after):
            resolved = changed.resolve()
            if self._is_protected(resolved):
                raise ScopeViolationError(f"changed file is under a protected path: {resolved}")
            if str(resolved) not in authorised:
                raise ScopeViolationError(f"unauthorized file changed: {resolved}")

    def _run_validation_gates(self, task: Task) -> list[GateEvidence]:
        failures: list[str] = []
        for item in task.authorized_files:
            path = self._resolve_task_path(item)
            if path.suffix == ".py":
                try:
                    ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                except (OSError, SyntaxError) as exc:
                    failures.append(f"{path}: {exc}")
        if failures:
            return [GateEvidence("syntax_import", False, 1, "", "\n".join(failures))]
        return [GateEvidence("syntax_import", True, 0, "syntax checks passed", "")]

    def _run_command(self, command: list[str], timeout: int | None = None) -> tuple[int, str, str]:
        if not command or any(not isinstance(part, str) for part in command):
            return 2, "", "invalid command"
        proc = subprocess.Popen(
            command,
            cwd=self.config.repository_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=False,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout or self.config.command_timeout)
            return int(proc.returncode or 0), stdout or "", stderr or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                stdout, stderr = proc.communicate()
            except Exception:
                stdout, stderr = "", ""
            return 124, stdout or "", (stderr or "") + "\ncommand timed out"

    def _run_opencode_worker(self, agent: str, message: str) -> TaskResult:
        command = ["opencode", "run", "--agent", agent, "--auto", "--format", "json", message]
        proc = subprocess.Popen(
            command,
            cwd=self.config.repository_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=False,
        )
        try:
            stdout, stderr = proc.communicate(timeout=self.config.agent_timeout)
            code = int(proc.returncode or 0)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                stdout, stderr = proc.communicate()
            except Exception:
                stdout, stderr = "", ""
            return TaskResult("", TaskStatus.BLOCKED, stdout or "", None, 124, (stderr or "") + "\nagent timed out")

        text_parts: list[str] = []
        session_id: str | None = None
        for line in (stdout or "").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("type") == "text" and isinstance(item.get("content"), str):
                text_parts.append(item["content"])
            elif item.get("type") == "session_id" and isinstance(item.get("session_id"), str):
                session_id = item["session_id"]
        return TaskResult("", TaskStatus.PASSED if code == 0 else TaskStatus.BLOCKED,
                          "\n".join(text_parts), session_id, code, stderr or None)

    def _run_planner(self) -> list[dict[str, Any]]:
        result = self._run_opencode_worker("plan", "Return a JSON array of scoped PHOENIX tasks.")
        try:
            parsed = json.loads(result.output)
        except json.JSONDecodeError as exc:
            raise ValueError("Failed to parse planner output") from exc
        if not isinstance(parsed, list) or not all(isinstance(x, dict) for x in parsed):
            raise ValueError("Failed to parse planner output")
        return parsed

    def _run_repairer(self, task: Task, evidence: list[GateEvidence]) -> bool:
        # Repair is deliberately opt-in; a deployment-specific adapter must be supplied.
        return False

    def _save_state(self) -> None:
        payload = {
            "run_id": self.run_id,
            "tasks": {
                key: {"description": value.description, "status": value.status.value}
                for key, value in self.tasks.items()
            },
        }
        self.state_dir.mkdir(parents=True, exist_ok=True)
        target = self.state_dir / f"run_{self.run_id}.json"
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        temp.replace(target)

    def execute_task(self, task: Task) -> TaskResult:
        self.tasks[task.task_id] = task
        try:
            for item in task.authorized_files:
                self._resolve_task_path(item)
        except ScopeViolationError as exc:
            task.status = TaskStatus.BLOCKED
            self._save_state()
            return TaskResult(task.task_id, TaskStatus.BLOCKED, "", None, 1, str(exc))

        before = self._get_file_snapshot(self._get_all_repository_files())
        task.status = TaskStatus.RUNNING
        evidence = self._run_validation_gates(task)
        attempts = 0
        while any(not item.passed for item in evidence) and attempts < self.config.max_repair_attempts:
            attempts += 1
            if not self._run_repairer(task, evidence):
                break
            evidence = self._run_validation_gates(task)

        after = self._get_file_snapshot(self._get_all_repository_files())
        try:
            self._validate_scope(before, after, task)
        except ScopeViolationError as exc:
            task.status = TaskStatus.BLOCKED
            self._save_state()
            return TaskResult(task.task_id, TaskStatus.BLOCKED, "", None, 1, str(exc))

        failed = [item for item in evidence if not item.passed]
        if failed:
            task.status = TaskStatus.BLOCKED
            error = "; ".join(item.stderr for item in failed if item.stderr) or "validation gate failed"
            result = TaskResult(task.task_id, TaskStatus.BLOCKED, "", None, 1, error)
        else:
            task.status = TaskStatus.PASSED
            result = TaskResult(task.task_id, TaskStatus.PASSED, "validation passed", None, 0)
        self._save_state()
        return result
