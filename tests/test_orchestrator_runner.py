#!/usr/bin/env python3
"""
Tests for the PHOENIX orchestrator runner.
"""

import json
import os
import subprocess
import sys
import tempfile
from typing import Dict, Any
from unittest.mock import patch, MagicMock
from pathlib import Path

import pytest

# Add the orchestrator directory to the path so we can import the runner
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../.phoenix/orchestrator'))

from runner import OrchestratorConfig, Orchestrator, Task, TaskStatus, TaskResult, GateEvidence

# Helper function to create a temporary config file
def create_temp_config(config_dict: Dict[str, Any]) -> str:
    fd, path = tempfile.mkstemp(suffix='.json', text=True)
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(config_dict, f)
        return path
    except Exception:
        os.close(fd)
        raise

class TestOrchestratorConfig:
    def test_valid_config(self) -> None:
        config_dict = {
            "repository": "/home/phoenix/phoenix-final",
            "production_protected": [
                "/home/ubuntu/power-crypto-bot",
                "/home/ubuntu/ManusBot/.env",
                "/home/ubuntu/power-crypto-bot/.env"
            ],
            "execution": {
                "paper_only": True,
                "live_orders": False,
                "auto_push": False,
                "auto_commit": False,
                "auto_tag": False,
                "max_parallel_workers": 2,
                "max_repair_attempts_per_task": 4,
                "max_review_rounds": 3,
                "command_timeout_seconds": 900,
                "agent_timeout_seconds": 900
            },
            "gates": {
                "syntax_import": True,
                "targeted_tests": True,
                "full_pytest": True,
                "ruff": True,
                "mypy": True,
                "diff_check": True,
                "forbidden_content_scan": True,
                "unauthorized_file_scan": True,
                "security_review": True,
                "independent_review": True,
                "paper_only_invariant": True,
                "production_path_integrity": True
            },
            "failure_policy": {
                "missing_dependency": "BLOCK",
                "ambiguous_requirement": "BLOCK",
                "invalid_generated_code": "REPAIR",
                "test_failure": "REPAIR",
                "lint_failure": "REPAIR",
                "type_failure": "REPAIR",
                "security_failure": "BLOCK",
                "protected_path_attempt": "BLOCK",
                "live_execution_attempt": "BLOCK",
                "repeated_failure": "ROLLBACK_AND_BLOCK"
            },
            "promotion": {
                "require_all_gates_pass": True,
                "require_independent_review": True,
                "require_clean_worktree_except_authorized_changes": True,
                "never_promote_partial_task": True
            }
        }
        config_path = create_temp_config(config_dict)
        try:
            config = OrchestratorConfig(Path(config_path))
            assert config.repository_path == Path("/home/phoenix/phoenix-final").resolve()
            assert len(config.protected_paths) == 3
            assert config.max_repair_attempts == 4
            assert config.command_timeout == 900
            assert config.agent_timeout == 900
        finally:
            os.unlink(config_path)

    def test_invalid_repository_path(self) -> None:
        config_dict = {
            "repository": "/home/ubuntu/power-crypto-bot",  # This is a protected path, but also not the current repo
            "production_protected": [],
            "execution": {
                "max_repair_attempts_per_task": 4,
                "command_timeout_seconds": 900,
                "agent_timeout_seconds": 900
            },
            "gates": {},
            "failure_policy": {},
            "promotion": {}
        }
        config_path = create_temp_config(config_dict)
        try:
            with pytest.raises(ValueError, match="Configured repository"):
                OrchestratorConfig(Path(config_path))
        finally:
            os.unlink(config_path)

    def test_missing_max_repair_attempts(self) -> None:
        config_dict = {
            "repository": "/home/phoenix/phoenix-final",
            "production_protected": [],
            "execution": {
                "command_timeout_seconds": 900,
                "agent_timeout_seconds": 900
                # missing max_repair_attempts_per_task
            },
            "gates": {},
            "failure_policy": {},
            "promotion": {}
        }
        config_path = create_temp_config(config_dict)
        try:
            with pytest.raises(ValueError, match="max_repair_attempts_per_task must be a non-negative integer"):
                OrchestratorConfig(Path(config_path))
        finally:
            os.unlink(config_path)

    def test_negative_max_repair_attempts(self) -> None:
        config_dict = {
            "repository": "/home/phoenix/phoenix-final",
            "production_protected": [],
            "execution": {
                "max_repair_attempts_per_task": -1,
                "command_timeout_seconds": 900,
                "agent_timeout_seconds": 900
            },
            "gates": {},
            "failure_policy": {},
            "promotion": {}
        }
        config_path = create_temp_config(config_dict)
        try:
            with pytest.raises(ValueError, match="max_repair_attempts_per_task must be a non-negative integer"):
                OrchestratorConfig(Path(config_path))
        finally:
            os.unlink(config_path)

class TestOrchestrator:
    def setup_method(self) -> None:
        # Create a temporary directory for the test repository
        self.test_repo = tempfile.mkdtemp()
        self.original_cwd = os.getcwd()
        os.chdir(self.test_repo)
        # Initialize a git repo
        subprocess.run(["git", "init"], check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test User"], check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], check=True, capture_output=True)
        # Create a minimal orchestrator config in the test repo
        os.makedirs(".phoenix/orchestrator", exist_ok=True)
        config_dict = {
            "repository": self.test_repo,
            "production_protected": [
                "/home/ubuntu/power-crypto-bot",
                "/home/ubuntu/ManusBot/.env",
                "/home/ubuntu/power-crypto-bot/.env"
            ],
            "execution": {
                "paper_only": True,
                "live_orders": False,
                "auto_push": False,
                "auto_commit": False,
                "auto_tag": False,
                "max_parallel_workers": 2,
                "max_repair_attempts_per_task": 1,  # Set to 1 for testing repair limit
                "max_review_rounds": 3,
                "command_timeout_seconds": 10,  # Short timeout for testing
                "agent_timeout_seconds": 10
            },
            "gates": {
                "syntax_import": True,
                "targeted_tests": True,
                "full_pytest": True,
                "ruff": True,
                "mypy": True,
                "diff_check": True,
                "forbidden_content_scan": True,
                "unauthorized_file_scan": True,
                "security_review": True,
                "independent_review": True,
                "paper_only_invariant": True,
                "production_path_integrity": True
            },
            "failure_policy": {
                "missing_dependency": "BLOCK",
                "ambiguous_requirement": "BLOCK",
                "invalid_generated_code": "REPAIR",
                "test_failure": "REPAIR",
                "lint_failure": "REPAIR",
                "type_failure": "REPAIR",
                "security_failure": "BLOCK",
                "protected_path_attempt": "BLOCK",
                "live_execution_attempt": "BLOCK",
                "repeated_failure": "ROLLBACK_AND_BLOCK"
            },
            "promotion": {
                "require_all_gates_pass": True,
                "require_independent_review": True,
                "require_clean_worktree_except_authorized_changes": True,
                "never_promote_partial_task": True
            }
        }
        with open(".phoenix/orchestrator/config.json", 'w') as f:
            json.dump(config_dict, f)
        self.config = OrchestratorConfig(Path(".phoenix/orchestrator/config.json"))
        self.orchestrator = Orchestrator(self.config)

    def teardown_method(self) -> None:
        os.chdir(self.original_cwd)
        # Clean up the temporary directory
        import shutil
        shutil.rmtree(self.test_repo)

    def test_task_status_transitions(self) -> None:
        # Create the test file in the test repo
        test_file = os.path.join(self.test_repo, "test.py")
        with open(test_file, 'w') as f:
            f.write("print('hello')")
        task = Task(
            task_id="test1",
            description="Test task",
            authorized_files=[test_file],
            status=TaskStatus.PENDING
        )
        assert task.status == TaskStatus.PENDING
        # Simulate running the task (we'll mock the internal methods)
        with patch.object(self.orchestrator, '_run_validation_gates', return_value=[]), \
             patch.object(self.orchestrator, '_validate_scope'):
            result = self.orchestrator.execute_task(task)
            # After execution, the task should be PASSED (since we mocked everything to pass)
            assert result.status == TaskStatus.PASSED
            # The task object in the orchestrator should also be updated
            assert self.orchestrator.tasks["test1"].status == TaskStatus.PASSED

    def test_protected_path_rejection(self) -> None:
        # Try to create a task that includes a protected path
        protected_path = "/home/ubuntu/power-crypto-bot/somefile.txt"
        task = Task(
            task_id="test2",
            description="Test task with protected path",
            authorized_files=[protected_path],
            status=TaskStatus.PENDING
        )
        # We need to mock the file snapshot and validation to see if it rejects
        with patch.object(self.orchestrator, '_get_file_snapshot') as mock_snapshot, \
              patch.object(self.orchestrator, '_run_validation_gates', return_value=[]):
            # Make the snapshot return something for the protected path
            mock_snapshot.return_value = {protected_path: "dummy_hash"}
            # Execute the task
            result = self.orchestrator.execute_task(task)
            # The orchestrator should detect that the protected path is being touched and block it
            # However, note that our _validate_scope is called after the task execution (in the repair loop?).
            # Actually, in our implementation, _validate_scope is called after the review step.
            # But we are mocking the review and validation gates to pass, so it will reach the scope validation.
            # We expect a ScopeViolationError to be raised and caught, leading to a BLOCKED status.
            # Let's check the result.
            assert result.status == TaskStatus.BLOCKED
            assert result.error is not None and "under a protected path" in result.error

    def test_jsonl_opencode_parsing(self) -> None:
        # We'll test the _run_opencode_worker method by mocking subprocess
        mock_proc = MagicMock()
        mock_proc.communicate.return_value = (
            '{"type": "text", "content": "Hello"}\n'
            '{"type": "session_id", "session_id": "ses_123"}\n'
            '{"type": "text", "content": "World"}\n',
            ""
        )
        mock_proc.returncode = 0
        with patch("subprocess.Popen", return_value=mock_proc) as mock_popen:
            result = self.orchestrator._run_opencode_worker("test_agent", "test message")
            assert result.session_id == "ses_123"
            assert result.output == "Hello\nWorld"
            assert result.return_code == 0
            # Check that the command was called correctly
            args, kwargs = mock_popen.call_args
            assert args[0] == ["opencode", "run", "--agent", "test_agent", "--auto", "--format", "json", "test message"]
            assert kwargs["cwd"] == self.orchestrator.config.repository_path

    def test_timeout_handling(self) -> None:
        # Test that a timeout in _run_command raises TimeoutError and returns a non-zero return code
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.communicate.side_effect = subprocess.TimeoutExpired(cmd="test", timeout=5)
            mock_popen.return_value = mock_proc
            return_code, stdout, stderr = self.orchestrator._run_command(["sleep", "100"], timeout=1)
            assert return_code != 0
            assert "timed out" in stderr
            # Check that the process was killed
            mock_proc.kill.assert_called_once()

    def test_unauthorized_file_detection(self) -> None:
        # Create the authorized file in the test repo
        auth_file = os.path.join(self.test_repo, "authorized.py")
        with open(auth_file, 'w') as f:
            f.write("# Authorized file")
        # Create an unauthorized file
        unauth_file = os.path.join(self.test_repo, "unauthorized.py")
        with open(unauth_file, 'w') as f:
            f.write("# Unauthorized file")
        # Create a task with an authorized file
        task = Task(
            task_id="test3",
            description="Test task",
            authorized_files=[auth_file],
            status=TaskStatus.PENDING
        )
        # Mock the validation gates to pass, but then check scope
        with patch.object(self.orchestrator, '_run_validation_gates', return_value=[]):
            # We need to mock the file snapshot to capture the state before
            # The orchestrator will take a snapshot before and after.
            # We'll let it take the snapshot normally, but then we'll change an unauthorized file during the task.
            # However, we are mocking the worker and review, so we need to simulate the change.
            # Instead, we'll directly test the _validate_scope method.
            before_snapshot = self.orchestrator._get_file_snapshot([Path(auth_file), Path(unauth_file)])
            # Now, simulate a change to the unauthorized file
            with open(unauth_file, 'w') as f:
                f.write("# Changed unauthorized file")
            # This should raise a ScopeViolationError when we check the scope
            # We'll get all repository files and take a snapshot, then detect changes
            all_files = self.orchestrator._get_all_repository_files()
            after_snapshot = self.orchestrator._get_file_snapshot(all_files)
            changed_files = self.orchestrator._detect_changes_between_snapshots(before_snapshot, after_snapshot)
            authorized_set = set(task.authorized_files)
            scope_violated = False
            for changed in changed_files:
                if str(changed) not in authorized_set:
                    scope_violated = True
                    break
            assert scope_violated, "Expected scope violation due to unauthorized file change"

    def test_gate_failure(self) -> None:
        task = Task(
            task_id="test4",
            description="Test task",
            authorized_files=["test.py"],
            status=TaskStatus.PENDING
        )
        # Create the test file
        test_file = os.path.join(self.test_repo, "test.py")
        with open(test_file, 'w') as f:
            f.write("print('hello')")
        # Make the syntax_import gate fail by making the file have a syntax error
        with open(test_file, 'w') as f:
            f.write("print('hello")  # Missing closing quote
        # Run the validation gates
        gate_evidence = self.orchestrator._run_validation_gates(task)
        # Find the syntax_import gate
        syntax_gate = None
        for gate in gate_evidence:
            if gate.name == "syntax_import":
                syntax_gate = gate
                break
        assert syntax_gate is not None
        assert not syntax_gate.passed
        assert syntax_gate.return_code != 0

    def test_repair_attempt_limit(self) -> None:
        # Create the test file in the test repo
        test_file = os.path.join(self.test_repo, "test.py")
        with open(test_file, 'w') as f:
            f.write("print('hello')")
        task = Task(
            task_id="test5",
            description="Test task",
            authorized_files=[test_file],
            status=TaskStatus.PENDING
        )
        # We'll make the validation gates fail and the repairer not fix it, so it should block after max attempts
        # Set max_repair_attempts to 1 (as in the config)
        with patch.object(self.orchestrator, '_run_validation_gates') as mock_gates, \
              patch.object(self.orchestrator, '_run_repairer') as mock_repairer, \
              patch.object(self.orchestrator, '_validate_scope'):
            # Make the gates fail
            mock_gates.return_value = [
                GateEvidence(name="syntax_import", passed=False, return_code=1, stdout="", stderr="")
            ]
            # Make the repairer do nothing (it will return True but not fix the gates)
            mock_repairer.return_value = True
            # Execute the task
            result = self.orchestrator.execute_task(task)
            # After the initial attempt and one repair attempt, it should be blocked
            assert result.status == TaskStatus.BLOCKED
            # Check that the repairer was called exactly once (max_repair_attempts=1)
            assert mock_repairer.call_count == 1
            assert mock_repairer.call_count == 1

    def test_malformed_planner_output(self) -> None:
        # Test that the planner raises an error on malformed output
        with patch.object(self.orchestrator, '_run_opencode_worker') as mock_worker:
            mock_worker.return_value = TaskResult(
                task_id="",
                status=TaskStatus.PASSED,
                output="not a json list",
                session_id=None,
                return_code=0
            )
            with pytest.raises(ValueError, match="Failed to parse planner output"):
                self.orchestrator._run_planner()

    def test_report_and_state_generation(self) -> None:
        test_file = os.path.join(self.test_repo, "test.py")
        with open(test_file, 'w') as f:
            f.write("print('hello')")
        task = Task(
            task_id="test6",
            description="Test task",
            authorized_files=[test_file],
            status=TaskStatus.PENDING
        )
        # Mock everything to pass
        with patch.object(self.orchestrator, '_run_validation_gates', return_value=[]), \
             patch.object(self.orchestrator, '_validate_scope'):
            result = self.orchestrator.execute_task(task)
            assert result.status == TaskStatus.PASSED
            # Check that the state file was created
            state_file = self.orchestrator.state_dir / f"run_{self.orchestrator.run_id}.json"
            assert state_file.exists()
            # Check that the report file was created (if we ran from spec, but we didn't)
            # We'll just check that the state file has the task
            with open(state_file, 'r') as f:
                state = json.load(f)
            assert "tasks" in state
            assert task.task_id in state["tasks"]
            assert state["tasks"][task.task_id]["status"] == TaskStatus.PASSED.value

if __name__ == "__main__":
    pytest.main([__file__])
