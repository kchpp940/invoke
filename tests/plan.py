import json
import os
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from invoke import Collection, Config, Context, Executor, Program, Task
from invoke.plan import (
    EnvironmentComparator,
    ExecutionPlan,
    ExecutionRecorder,
    PlanManager,
    TaskExecutionProfile,
    format_diff_report,
)

pytestmark = pytest.mark.usefixtures("integration")


class TaskExecutionProfile_:
    def test_duration_calculation(self):
        profile = TaskExecutionProfile(
            name="test",
            called_as="test",
            args=(),
            kwargs={},
            start_time=100.0,
            end_time=105.5,
            exit_status=0,
        )
        assert profile.duration == 5.5


class ExecutionPlan_:
    def test_to_dict_and_from_dict(self):
        plan = ExecutionPlan(
            name="my_plan",
            created_at="2024-01-01T00:00:00",
            tasks=[{"name": "task1", "kwargs": {"foo": "bar"}}],
            config_sources={"user": "/home/user/.invoke.yaml"},
            environment={"INVOKE_DEBUG": "1"},
            original_args=["inv", "task1"],
            description="A test plan",
        )
        data = plan.to_dict()
        restored = ExecutionPlan.from_dict(data)

        assert restored.name == plan.name
        assert restored.created_at == plan.created_at
        assert restored.tasks == plan.tasks
        assert restored.config_sources == plan.config_sources
        assert restored.environment == plan.environment
        assert restored.original_args == plan.original_args
        assert restored.description == plan.description


class PlanManager_:
    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()

    def test_list_plans_empty(self):
        config = Config(overrides={"plans": {"directory": self.temp_dir}})
        manager = PlanManager(config)
        assert manager.list_plans() == []

    def test_save_and_load_plan(self):
        config = Config(overrides={"plans": {"directory": self.temp_dir}})
        manager = PlanManager(config)

        plan = manager.save_plan(
            name="test_plan",
            tasks=[{"name": "mytask", "kwargs": {"x": 1}}],
            config_sources={},
            environment={},
            original_args=["inv", "mytask"],
            description="Test",
        )

        assert plan.name == "test_plan"
        loaded = manager.load_plan("test_plan")
        assert loaded is not None
        assert loaded.name == "test_plan"
        assert loaded.description == "Test"

    def test_list_plans(self):
        config = Config(overrides={"plans": {"directory": self.temp_dir}})
        manager = PlanManager(config)

        manager.save_plan("plan1", [], {}, {}, [], "")
        manager.save_plan("plan2", [], {}, {}, [], "")

        plans = manager.list_plans()
        assert sorted(plans) == ["plan1", "plan2"]

    def test_delete_plan(self):
        config = Config(overrides={"plans": {"directory": self.temp_dir}})
        manager = PlanManager(config)

        manager.save_plan("plan_to_delete", [], {}, {}, [], "")
        assert manager.load_plan("plan_to_delete") is not None

        assert manager.delete_plan("plan_to_delete") is True
        assert manager.load_plan("plan_to_delete") is None

    def test_delete_nonexistent_plan(self):
        config = Config(overrides={"plans": {"directory": self.temp_dir}})
        manager = PlanManager(config)
        assert manager.delete_plan("nonexistent") is False


def _create_task(name, body=None):
    """Helper to create a Task with proper name"""
    if body is None:
        def dummy(c):
            pass
        body = dummy
    t = Task(body, name=name)
    return t


class ExecutionRecorder_:
    def setup_method(self):
        self.task1 = _create_task("task1")
        self.task2 = _create_task("task2")
        coll = Collection()
        coll.add_task(self.task1, name="task1")
        coll.add_task(self.task2, name="task2")
        self.collection = coll
        self.config = Config()

    def test_start_and_end_task(self):
        recorder = ExecutionRecorder(self.config)

        recorder.start_task(
            task=self.task1,
            called_as="task1",
            args=(),
            kwargs={"foo": "bar"},
            dependencies=[],
        )
        recorder.end_task(exit_status=0)

        assert len(recorder.task_profiles) == 1
        profile = recorder.task_profiles[0]
        assert profile.name == "task1"
        assert profile.kwargs == {"foo": "bar"}
        assert profile.exit_status == 0
        assert profile.duration >= 0

    def test_was_successful_all_pass(self):
        recorder = ExecutionRecorder(self.config)
        recorder.start_task(self.task1, "task1", (), {}, [])
        recorder.end_task(0)
        recorder.start_task(self.task2, "task2", (), {}, [])
        recorder.end_task(0)
        assert recorder.was_successful() is True

    def test_was_successful_some_fail(self):
        recorder = ExecutionRecorder(self.config)
        recorder.start_task(self.task1, "task1", (), {}, [])
        recorder.end_task(0)
        recorder.start_task(self.task2, "task2", (), {}, [])
        recorder.end_task(1)
        assert recorder.was_successful() is False

    def test_get_config_sources(self):
        recorder = ExecutionRecorder(self.config)
        sources = recorder.get_config_sources()
        assert isinstance(sources, dict)

    def test_get_environment_snapshot(self):
        recorder = ExecutionRecorder(self.config)
        env = recorder.get_environment_snapshot()
        assert "PYTHON_VERSION" in env
        assert "PLATFORM" in env


class EnvironmentComparator_:
    def test_compare_configs_no_diff(self):
        plan_config = {"run": {"echo": False}}
        current_config = {"run": {"echo": False}}
        diffs = EnvironmentComparator.compare_configs(plan_config, current_config)
        assert diffs["added"] == []
        assert diffs["removed"] == []
        assert diffs["modified"] == []

    def test_compare_configs_with_diffs(self):
        plan_config = {"old_key": "value"}
        current_config = {"new_key": "value"}
        diffs = EnvironmentComparator.compare_configs(plan_config, current_config)
        assert "new_key" in diffs["added"]
        assert "old_key" in diffs["removed"]
        assert len(diffs["modified"]) == 0

    def test_compare_configs_nested_modified(self):
        plan_config = {"run": {"echo": False}}
        current_config = {"run": {"echo": True}}
        diffs = EnvironmentComparator.compare_configs(plan_config, current_config)
        assert len(diffs["modified"]) == 1
        assert diffs["modified"][0]["key"] == "run"

    def test_compare_environments(self):
        plan_env = {"INVOKE_DEBUG": "1"}
        current_env = {"INVOKE_DEBUG": "0", "INVOKE_OTHER": "value"}
        diffs = EnvironmentComparator.compare_environments(plan_env, current_env)
        assert "INVOKE_OTHER" in diffs["added"]
        assert any(m["key"] == "INVOKE_DEBUG" for m in diffs["modified"])

    def test_compare_plan_with_current(self):
        plan = ExecutionPlan(
            name="test",
            created_at="2024-01-01",
            tasks=[],
            config_sources={},
            environment={},
            original_args=[],
        )
        diffs = EnvironmentComparator.compare_plan_with_current(plan)
        assert "has_differences" in diffs


class format_diff_report_:
    def test_no_differences(self):
        diffs = {
            "config_differences": {"added": [], "removed": [], "modified": []},
            "env_differences": {"added": [], "removed": [], "modified": []},
            "has_differences": False,
        }
        report = format_diff_report(diffs)
        assert "No differences found" in report

    def test_with_differences(self):
        diffs = {
            "config_differences": {
                "added": ["new_key"],
                "removed": ["old_key"],
                "modified": [
                    {"key": "run.echo", "plan_value": False, "current_value": True}
                ],
            },
            "env_differences": {
                "added": ["NEW_VAR"],
                "removed": ["OLD_VAR"],
                "modified": [
                    {"key": "INVOKE_DEBUG", "plan_value": "1", "current_value": "0"}
                ],
            },
            "has_differences": True,
        }
        report = format_diff_report(diffs)
        assert "Added Keys" in report
        assert "Removed Keys" in report
        assert "Modified Values" in report
        assert "new_key" in report
        assert "old_key" in report


class Executor_with_recorder_:
    def setup_method(self):
        self.task1 = _create_task("task1")
        self.task2 = _create_task("task2")
        coll = Collection()
        coll.add_task(self.task1, name="task1")
        coll.add_task(self.task2, name="task2")
        self.collection = coll
        self.config = Config()

    def test_recorder_records_task_execution(self):
        recorder = ExecutionRecorder(self.config)
        executor = Executor(
            collection=self.collection,
            config=self.config,
            recorder=recorder,
        )
        executor.execute("task1")

        assert len(recorder.task_profiles) == 1
        assert recorder.task_profiles[0].name == "task1"
        assert recorder.task_profiles[0].exit_status == 0

    def test_recorder_records_multiple_tasks_with_deps(self):
        recorder = ExecutionRecorder(self.config)
        executor = Executor(
            collection=self.collection,
            config=self.config,
            recorder=recorder,
        )
        executor.execute("task1", "task2")

        assert len(recorder.task_profiles) == 2
        names = [p.name for p in recorder.task_profiles]
        assert "task1" in names
        assert "task2" in names


class Program_plan_integration_:
    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()

    def test_list_plans_argument(self, capsys):
        @patch("invoke.program.PlanManager")
        def run_test(mock_manager_class):
            mock_manager = Mock()
            mock_manager.list_plans.return_value = ["plan1", "plan2"]
            mock_manager.load_plan.return_value = ExecutionPlan(
                name="plan1",
                created_at="2024-01-01",
                tasks=[],
                config_sources={},
                environment={},
                original_args=[],
                description="Test plan",
            )
            mock_manager_class.return_value = mock_manager

            p = Program()
            try:
                p.run("inv --list-plans", exit=False)
            except Exception:
                pass

            mock_manager.list_plans.assert_called_once()
            captured = capsys.readouterr()
            assert "plan1" in captured.out or "plan2" in captured.out

        run_test()

    def test_diff_plan_argument(self, capsys):
        @patch("invoke.program.PlanManager")
        def run_test(mock_manager_class):
            mock_manager = Mock()
            mock_manager.load_plan.return_value = ExecutionPlan(
                name="myplan",
                created_at="2024-01-01",
                tasks=[],
                config_sources={},
                environment={},
                original_args=[],
                description="Test",
            )
            mock_manager_class.return_value = mock_manager

            p = Program()
            try:
                p.run("inv --diff-plan myplan", exit=False)
            except Exception:
                pass

            mock_manager.load_plan.assert_called_once_with("myplan")

        run_test()
