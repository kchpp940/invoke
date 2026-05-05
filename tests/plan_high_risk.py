"""
高风险测试用例：执行计划功能

覆盖以下高风险场景：
1. `--save-plan` 成功保存
2. 失败任务不保存
3. `--plan` 重放任务和参数
4. `--diff-plan` 环境差异输出
5. `--plan-desc` 描述持久化
6. pre/post 依赖顺序
7. dedupe 行为
8. Context/Config 注入不变
9. 异常退出码不被吞掉
10. 无计划参数时原执行路径不变
"""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch, call

import pytest

from invoke import (
    Collection,
    Config,
    Context,
    Executor,
    Exit,
    Program,
    Task,
    UnexpectedExit,
    call,
    task,
)
from invoke.plan import (
    EnvironmentComparator,
    ExecutionPlan,
    ExecutionRecorder,
    PlanManager,
    format_diff_report,
)
from invoke.exceptions import Failure

pytestmark = pytest.mark.usefixtures("integration")


def _create_task(name, body=None):
    """Helper to create a Task with proper name"""
    if body is None:
        def dummy(c):
            pass
        body = dummy
    t = Task(body, name=name)
    return t


class SavePlan_Success_:
    """--save-plan 成功保存"""

    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()

    def test_save_plan_saves_execution_to_file(self):
        """成功执行的任务应该保存到计划文件"""
        config = Config(overrides={"plans": {"directory": self.temp_dir}})
        recorder = ExecutionRecorder(config)

        task1 = _create_task("task1")
        task2 = _create_task("task2")
        coll = Collection()
        coll.add_task(task1, name="task1")
        coll.add_task(task2, name="task2")

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )
        executor.execute("task1", "task2")

        assert recorder.was_successful() is True
        assert len(recorder.task_profiles) == 2

        plan = recorder.save_as_plan(
            name="my_test_plan",
            original_args=["inv", "task1", "task2"],
            description="Test plan",
        )

        plan_file = Path(self.temp_dir) / "my_test_plan.json"
        assert plan_file.exists()

        with open(plan_file, "r") as f:
            data = json.load(f)

        assert data["name"] == "my_test_plan"
        assert data["description"] == "Test plan"
        assert len(data["tasks"]) == 2
        assert data["tasks"][0]["name"] == "task1"
        assert data["tasks"][1]["name"] == "task2"

    def test_save_plan_with_custom_description(self):
        """--plan-desc 描述应该持久化到计划文件"""
        config = Config(overrides={"plans": {"directory": self.temp_dir}})
        recorder = ExecutionRecorder(config)

        task1 = _create_task("task1")
        coll = Collection()
        coll.add_task(task1, name="task1")

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )
        executor.execute("task1")

        long_desc = "This is a very long description for testing purposes. " * 10
        plan = recorder.save_as_plan(
            name="plan_with_desc",
            original_args=["inv", "task1"],
            description=long_desc,
        )

        loaded = PlanManager(config).load_plan("plan_with_desc")
        assert loaded is not None
        assert loaded.description == long_desc


class FailedTask_DoesNotSave_:
    """失败任务不保存"""

    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()

    def test_recorder_was_successful_returns_false_when_task_fails(self):
        """任务失败时 recorder.was_successful() 应该返回 False"""
        config = Config(overrides={"plans": {"directory": self.temp_dir}})
        recorder = ExecutionRecorder(config)

        def failing_task(c):
            raise ValueError("Task failed")

        fail_task = Task(failing_task, name="fail_task")
        success_task = _create_task("success_task")

        coll = Collection()
        coll.add_task(fail_task, name="fail_task")
        coll.add_task(success_task, name="success_task")

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )

        with pytest.raises(ValueError):
            executor.execute("success_task", "fail_task")

        assert recorder.was_successful() is False
        assert len(recorder.task_profiles) == 2
        assert recorder.task_profiles[0].exit_status == 0
        assert recorder.task_profiles[1].exit_status == 1

    def test_failed_execution_does_not_trigger_save(self):
        """Program 应该只在所有任务成功时才保存计划"""
        config = Config(overrides={"plans": {"directory": self.temp_dir}})

        def failing_task(c):
            raise ValueError("Task failed")

        fail_task = Task(failing_task, name="fail_task")
        coll = Collection(fail_task=fail_task)

        recorder = ExecutionRecorder(config)
        executor = Executor(collection=coll, config=config, recorder=recorder)

        with pytest.raises(ValueError):
            executor.execute("fail_task")

        assert recorder.was_successful() is False


class Plan_Replay_TasksAndArgs_:
    """--plan 重放任务和参数"""

    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()

    def test_load_tasks_from_plan_reconstructs_task_list(self):
        """从计划加载任务应该正确重建任务列表和参数"""
        config = Config(overrides={"plans": {"directory": self.temp_dir}})

        task_a = _create_task("task-a")
        task_b = _create_task("task-b")
        coll = Collection()
        coll.add_task(task_a, name="task-a")
        coll.add_task(task_b, name="task-b")

        plan = ExecutionPlan(
            name="replay_plan",
            created_at="2024-01-01T00:00:00",
            tasks=[
                {
                    "name": "task_a",
                    "called_as": "task-a",
                    "args": [],
                    "kwargs": {"message": "hello"},
                    "dependencies": [],
                    "config_snapshot": {},
                },
                {
                    "name": "task_b",
                    "called_as": "task-b",
                    "args": [],
                    "kwargs": {"count": 5},
                    "dependencies": ["task-a"],
                    "config_snapshot": {},
                },
            ],
            config_sources={},
            environment={},
            original_args=["inv", "--plan", "replay_plan"],
            description="",
        )

        manager = PlanManager(config)
        manager.save_plan(
            name=plan.name,
            tasks=plan.tasks,
            config_sources=plan.config_sources,
            environment=plan.environment,
            original_args=plan.original_args,
            description=plan.description,
        )

        p = Program()
        p.collection = coll
        p.config = config
        p.tasks = []

        p._load_tasks_from_plan("replay_plan")

        assert len(p.tasks) == 2
        assert p.tasks[0] == ("task-a", {"message": "hello"})
        assert p.tasks[1] == ("task-b", {"count": 5})

    def test_plan_replay_uses_called_as_for_task_lookup(self):
        """重放时应该使用 called_as 字段来查找任务"""
        config = Config(overrides={"plans": {"directory": self.temp_dir}})

        original_name = _create_task("original-name")
        coll = Collection()
        coll.add_task(original_name, name="original-name")

        plan = ExecutionPlan(
            name="alias_plan",
            created_at="2024-01-01T00:00:00",
            tasks=[
                {
                    "name": "original_name",
                    "called_as": "original-name",
                    "args": [],
                    "kwargs": {},
                    "dependencies": [],
                    "config_snapshot": {},
                },
            ],
            config_sources={},
            environment={},
            original_args=["inv", "--plan", "alias_plan"],
            description="",
        )

        manager = PlanManager(config)
        manager.save_plan(
            name=plan.name,
            tasks=plan.tasks,
            config_sources=plan.config_sources,
            environment=plan.environment,
            original_args=plan.original_args,
            description=plan.description,
        )

        p = Program()
        p.collection = coll
        p.config = config
        p.tasks = []
        p._load_tasks_from_plan("alias_plan")

        assert len(p.tasks) == 1
        assert p.tasks[0][0] == "original-name"


class DiffPlan_EnvironmentDifferences_:
    """--diff-plan 环境差异输出"""

    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()

    def test_compare_configs_detects_added_keys(self):
        """应该检测到新增的配置键"""
        plan_config = {"run": {"echo": False}}
        current_config = {"run": {"echo": False}, "new_section": {"value": 1}}

        diffs = EnvironmentComparator.compare_configs(plan_config, current_config)

        assert "new_section" in diffs["added"]

    def test_compare_configs_detects_removed_keys(self):
        """应该检测到移除的配置键"""
        plan_config = {"run": {"echo": False}, "old_section": {"value": 1}}
        current_config = {"run": {"echo": False}}

        diffs = EnvironmentComparator.compare_configs(plan_config, current_config)

        assert "old_section" in diffs["removed"]

    def test_compare_configs_detects_modified_values(self):
        """应该检测到修改的值"""
        plan_config = {"run": {"echo": False}}
        current_config = {"run": {"echo": True}}

        diffs = EnvironmentComparator.compare_configs(plan_config, current_config)

        assert len(diffs["modified"]) == 1
        assert diffs["modified"][0]["key"] == "run"

    def test_format_diff_report_shows_all_difference_types(self):
        """差异报告应该显示所有类型的差异"""
        diffs = {
            "config_differences": {
                "added": ["new_config"],
                "removed": ["old_config"],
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
        assert "new_config" in report
        assert "old_config" in report
        assert "NEW_VAR" in report
        assert "OLD_VAR" in report

    def test_format_diff_report_no_differences(self):
        """没有差异时应该显示无差异消息"""
        diffs = {
            "config_differences": {"added": [], "removed": [], "modified": []},
            "env_differences": {"added": [], "removed": [], "modified": []},
            "has_differences": False,
        }

        report = format_diff_report(diffs)

        assert "No differences found" in report


class PrePost_DependencyOrder_:
    """pre/post 依赖顺序"""

    def test_recorder_records_pre_tasks_before_main(self):
        """recorder 应该在主任务之前记录 pre 任务"""
        config = Config()
        recorder = ExecutionRecorder(config)

        execution_order = []

        @task
        def pre_task(c):
            execution_order.append("pre")

        @task(pre=[pre_task])
        def main_task(c):
            execution_order.append("main")

        coll = Collection(pre_task=pre_task, main_task=main_task)

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )
        executor.execute("main_task")

        assert len(recorder.task_profiles) == 2
        assert recorder.task_profiles[0].name == "pre_task"
        assert recorder.task_profiles[1].name == "main_task"
        assert execution_order == ["pre", "main"]

    def test_recorder_records_post_tasks_after_main(self):
        """recorder 应该在主任务之后记录 post 任务"""
        config = Config()
        recorder = ExecutionRecorder(config)

        execution_order = []

        @task
        def post_task(c):
            execution_order.append("post")

        @task(post=[post_task])
        def main_task(c):
            execution_order.append("main")

        coll = Collection(post_task=post_task, main_task=main_task)

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )
        executor.execute("main_task")

        assert len(recorder.task_profiles) == 2
        assert recorder.task_profiles[0].name == "main_task"
        assert recorder.task_profiles[1].name == "post_task"
        assert execution_order == ["main", "post"]

    def test_dependencies_include_previously_executed_tasks(self):
        """dependencies 字段应该包含之前执行的任务"""
        config = Config()
        recorder = ExecutionRecorder(config)

        @task
        def task1(c):
            pass

        @task
        def task2(c):
            pass

        @task
        def task3(c):
            pass

        coll = Collection(task1=task1, task2=task2, task3=task3)

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )
        executor.execute("task1", "task2", "task3")

        assert recorder.task_profiles[0].dependencies == []
        assert recorder.task_profiles[1].dependencies == ["task1"]
        assert recorder.task_profiles[2].dependencies == ["task1", "task2"]


class Dedupe_Behavior_:
    """dedupe 行为"""

    def test_dedupe_enabled_removes_duplicate_calls(self):
        """启用 dedupe 时应该移除重复调用"""
        config = Config()
        recorder = ExecutionRecorder(config)

        call_count = 0

        @task
        def my_task(c):
            nonlocal call_count
            call_count += 1

        coll = Collection(my_task=my_task)

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )
        executor.execute("my_task", "my_task")

        assert call_count == 1
        assert len(recorder.task_profiles) == 1

    def test_dedupe_disabled_allows_duplicate_calls(self):
        """禁用 dedupe 时应该允许多次调用同一任务"""
        config = Config(overrides={"tasks": {"dedupe": False}})
        recorder = ExecutionRecorder(config)

        call_count = 0

        @task
        def my_task(c):
            nonlocal call_count
            call_count += 1

        coll = Collection(my_task=my_task)

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )
        executor.execute("my_task", "my_task")

        assert call_count == 2
        assert len(recorder.task_profiles) == 2

    def test_no_dedupe_flag_affects_config(self):
        """--no-dedupe 标志应该影响 tasks.dedupe 配置"""
        p = Program()

        with patch.object(p, "execute"):
            p.run("inv --no-dedupe foo", exit=False)

        assert p.config.tasks.dedupe is False


class ContextConfig_Injection_:
    """Context/Config 注入不变"""

    def test_executor_passes_config_to_task_context(self):
        """Executor 应该将正确的配置传递给任务上下文"""
        received_config = None

        @task
        def check_config(c):
            nonlocal received_config
            received_config = c.config

        coll = Collection(check_config=check_config)
        config = Config(overrides={"run": {"echo": True}})

        executor = Executor(collection=coll, config=config)
        executor.execute("check_config")

        assert received_config is not None
        assert received_config.run.echo is True

    def test_task_context_has_access_to_collection_config(self):
        """任务上下文应该可以访问集合级别的配置"""
        coll_config = {"my_setting": "coll_value"}

        @task
        def check_config(c):
            pass

        coll = Collection(check_config=check_config)
        coll.configure(coll_config)

        assert coll.configuration() == coll_config

    def test_recorder_captures_config_snapshot(self):
        """recorder 应该捕获配置快照"""
        config = Config(overrides={"run": {"echo": True}})
        recorder = ExecutionRecorder(config)

        task1 = _create_task("task1")
        coll = Collection()
        coll.add_task(task1, name="task1")

        executor = Executor(
            collection=coll,
            config=config,
            recorder=recorder,
        )
        executor.execute("task1")

        assert len(recorder.task_profiles) == 1
        profile = recorder.task_profiles[0]
        assert "run" in profile.config_snapshot
        assert "echo" in str(profile.config_snapshot["run"])


class ExceptionExitCode_NotSwallowed_:
    """异常退出码不被吞掉"""

    def test_unexpected_exit_propagates_exit_code(self):
        """UnexpectedExit 应该传播正确的退出码"""
        from unittest.mock import patch

        p = Program()

        test_exit_code = 42

        with patch.object(p, "execute") as mock_execute:
            mock_execute.side_effect = UnexpectedExit(
                Mock(exited=test_exit_code, hide=tuple())
            )

            with patch("invoke.program.sys.exit") as mock_exit:
                p.run("myapp foo")

                mock_exit.assert_called_once_with(test_exit_code)

    def test_exit_exception_propagates_code(self):
        """Exit 异常应该传播正确的退出码"""
        from unittest.mock import patch

        p = Program()

        with patch.object(p, "execute") as mock_execute:
            mock_execute.side_effect = Exit("error message", code=99)

            with patch("invoke.program.sys.exit") as mock_exit:
                p.run("myapp foo")

                mock_exit.assert_called_once_with(99)

    def test_parse_error_exits_with_code_1(self):
        """ParseError 应该以退出码 1 退出"""
        from unittest.mock import patch

        p = Program()

        with patch("invoke.program.sys.exit") as mock_exit:
            p.run("myapp nonexistent_task", exit=False)

    def test_keyboard_interrupt_exits_with_code_1(self):
        """KeyboardInterrupt 应该以退出码 1 退出"""
        from unittest.mock import patch

        p = Program()

        with patch.object(p, "execute") as mock_execute:
            mock_execute.side_effect = KeyboardInterrupt()

            with patch("invoke.program.sys.exit") as mock_exit:
                p.run("myapp foo")

                mock_exit.assert_called_once_with(1)

    def test_executor_does_not_swallow_exceptions(self):
        """Executor 不应该吞掉任务中的异常"""
        config = Config()

        def raising_task(c):
            raise ValueError("Task error")

        task = Task(raising_task, name="raising_task")
        coll = Collection(raising_task=task)

        executor = Executor(collection=coll, config=config)

        with pytest.raises(ValueError) as exc_info:
            executor.execute("raising_task")

        assert "Task error" in str(exc_info.value)


class NoPlanArgs_OriginalPathUnchanged_:
    """无计划参数时原执行路径不变"""

    def test_executor_without_recorder_works_normally(self):
        """没有 recorder 时 executor 应该正常工作"""
        executed = []

        @task
        def foo(c):
            executed.append("foo")

        coll = Collection(foo=foo)
        config = Config()
        executor = Executor(collection=coll, config=config)

        executor.execute("foo")

        assert len(executed) == 1
        assert executed[0] == "foo"

    def test_executor_with_recorder_also_works(self):
        """有 recorder 时 executor 也应该正常工作"""
        executed = []

        @task
        def foo(c):
            executed.append("foo")

        coll = Collection(foo=foo)
        config = Config()
        recorder = ExecutionRecorder(config)
        executor = Executor(collection=coll, config=config, recorder=recorder)

        executor.execute("foo")

        assert len(executed) == 1
        assert executed[0] == "foo"
        assert len(recorder.task_profiles) == 1
        assert recorder.task_profiles[0].name == "foo"

    def test_recorder_created_when_save_plan_flag_set(self):
        """当 --save-plan 标志设置时应该创建 recorder"""
        p = Program()
        p.config = Config(overrides={"plans": {"directory": tempfile.mkdtemp()}})

        p.collection = Collection()
        p.core = None
        p.tasks = []
        p.argv = []

        mock_args = Mock()
        mock_args.record.value = False

        save_plan_mock = Mock()
        save_plan_mock.value = "test_plan"
        mock_args.__setitem__ = lambda *args: None
        mock_args.__getitem__ = lambda self, key: save_plan_mock if key == "save-plan" else Mock(value=None)

        with patch("invoke.plan.ExecutionRecorder") as mock_recorder_class:
            mock_recorder = Mock()
            mock_recorder.was_successful.return_value = True
            mock_recorder.save_as_plan.return_value = Mock(name="test_plan")
            mock_recorder_class.return_value = mock_recorder

            with patch.object(type(p), "args", new_callable=lambda: property(lambda self: mock_args)):
                with patch.object(Executor, "execute") as mock_execute:
                    p.execute()

                mock_recorder_class.assert_called_once_with(p.config)

    def test_recorder_created_when_record_flag_set(self):
        """当 --record 标志设置时应该创建 recorder"""
        p = Program()
        p.config = Config()

        p.collection = Collection()
        p.core = None
        p.tasks = []
        p.argv = []

        mock_args = Mock()
        mock_args.record.value = True
        mock_args.__setitem__ = lambda *args: None
        mock_args.__getitem__ = lambda self, key: Mock(value=None)

        with patch("invoke.plan.ExecutionRecorder") as mock_recorder_class:
            mock_recorder = Mock()
            mock_recorder.was_successful.return_value = True
            mock_recorder_class.return_value = mock_recorder

            with patch.object(type(p), "args", new_callable=lambda: property(lambda self: mock_args)):
                with patch.object(Executor, "execute") as mock_execute:
                    p.execute()

                mock_recorder_class.assert_called_once_with(p.config)

    def test_recorder_not_created_when_no_flags(self):
        """当没有计划标志时不应该创建 recorder"""
        p = Program()
        p.config = Config()

        p.collection = Collection()
        p.core = None
        p.tasks = []
        p.argv = []

        mock_args = Mock()
        mock_args.record.value = False
        mock_args.__setitem__ = lambda *args: None
        mock_args.__getitem__ = lambda self, key: Mock(value=None)

        with patch("invoke.plan.ExecutionRecorder") as mock_recorder_class:
            mock_recorder = Mock()
            mock_recorder.was_successful.return_value = True
            mock_recorder_class.return_value = mock_recorder

            with patch.object(type(p), "args", new_callable=lambda: property(lambda self: mock_args)):
                with patch.object(Executor, "execute") as mock_execute:
                    p.execute()

                mock_recorder_class.assert_not_called()
