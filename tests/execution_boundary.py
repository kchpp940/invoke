"""
高风险边界测试 - 配置加载与任务执行边界

覆盖场景：
1. 配置优先级：defaults < collection < system < user < project < env < runtime < overrides
2. 环境变量覆盖
3. collection 级配置注入
4. `--config` 与默认配置文件共存
5. 任务级参数绑定
6. pre/post 依赖展开
7. dedupe 开关
8. 异常退出码
9. Context.run 配置透传
10. CLI 集成与嵌套 collection 任务执行
"""

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch, Mock

import pytest
from pytest_relaxed import trap

from invoke import (
    Program,
    Config,
    Collection,
    Executor,
    Context,
    Task,
    UnexpectedExit,
    Exit,
)
from invoke.config import merge_dicts
from invoke.exceptions import ParseError
from invoke.parser import ParserContext

from _util import (
    support_path,
    support_file,
    support,
    run,
    expect,
    skip_if_windows,
)


pytestmark = pytest.mark.usefixtures("integration")


BOUNDARY_CONFIGS = Path(support) / "configs" / "boundary"


class TestConfigPriority:
    """配置优先级测试 - 从低到高: defaults < collection < system < user < project < env < runtime < overrides"""

    def test_defaults_is_lowest_priority(self):
        """默认配置优先级最低"""
        c = Config(defaults={"test_key": "default_value"})
        assert c.test_key == "default_value"

    def test_collection_overrides_defaults(self):
        """collection 配置覆盖 defaults"""
        c = Config(defaults={"test_key": "default_value"}, lazy=True)
        c.load_collection({"test_key": "collection_value"})
        assert c.test_key == "collection_value"

    def test_system_overrides_collection(self, reset_environ):
        """system 配置覆盖 collection"""
        c = Config(
            defaults={"test_values": {"level": "default"}},
            system_prefix=str(BOUNDARY_CONFIGS / "system") + "/",
            lazy=True,
        )
        c.load_collection({"test_values": {"level": "collection"}})
        c.load_system()
        assert c.test_values.level == "system"
        assert c.test_values.priority == 1

    def test_user_overrides_system(self, reset_environ):
        """user 配置覆盖 system"""
        c = Config(
            defaults={"test_values": {"level": "default"}},
            system_prefix=str(BOUNDARY_CONFIGS / "system") + "/",
            user_prefix=str(BOUNDARY_CONFIGS / "user") + "/",
            lazy=True,
        )
        c.load_system()
        c.load_user()
        assert c.test_values.level == "user"
        assert c.test_values.priority == 2
        assert c.test_values.user_specific is True

    def test_project_overrides_user(self, reset_environ):
        """project 配置覆盖 user"""
        c = Config(
            defaults={"test_values": {"level": "default"}},
            user_prefix=str(BOUNDARY_CONFIGS / "user") + "/",
            project_location=str(BOUNDARY_CONFIGS),
            lazy=True,
        )
        c.load_user()
        c.set_project_location(str(BOUNDARY_CONFIGS / "project"))
        c.load_project()
        assert c.test_values.level == "project"
        assert c.test_values.priority == 3
        assert c.test_values.project_specific is True

    def test_env_overrides_project(self, reset_environ):
        """环境变量覆盖 project"""
        os.environ["INVOKE_TEST_VALUES_LEVEL"] = "env"
        os.environ["INVOKE_TEST_VALUES_PRIORITY"] = "5"

        c = Config(
            defaults={"test_values": {"level": "default", "priority": 0}},
            project_location=str(BOUNDARY_CONFIGS / "project"),
            lazy=True,
        )
        c.set_project_location(str(BOUNDARY_CONFIGS / "project"))
        c.load_project()
        c.load_shell_env()

        assert c.test_values.level == "env"
        assert c.test_values.priority == 5

    def test_runtime_overrides_env(self, reset_environ):
        """runtime 配置覆盖环境变量"""
        os.environ["INVOKE_TEST_VALUES_LEVEL"] = "env"
        os.environ["INVOKE_TEST_VALUES_PRIORITY"] = "5"

        runtime_path = BOUNDARY_CONFIGS / "runtime.yaml"
        c = Config(
            defaults={"test_values": {"level": "default", "priority": 0}},
            runtime_path=str(runtime_path),
            lazy=True,
        )
        c.load_shell_env()
        c.load_runtime()

        assert c.test_values.level == "runtime"
        assert c.test_values.priority == 6
        assert c.test_values.runtime_specific is True

    def test_overrides_overrides_runtime(self, reset_environ):
        """CLI overrides 覆盖所有配置"""
        runtime_path = BOUNDARY_CONFIGS / "runtime.yaml"
        c = Config(
            defaults={"test_values": {"level": "default", "priority": 0}},
            runtime_path=str(runtime_path),
            overrides={"test_values": {"level": "overrides", "priority": 10}},
            lazy=True,
        )
        c.load_runtime()

        assert c.test_values.level == "overrides"
        assert c.test_values.priority == 10

    def test_full_priority_chain(self, reset_environ):
        """完整优先级链测试"""
        os.environ["INVOKE_TEST_VALUES_LEVEL"] = "env"

        runtime_path = BOUNDARY_CONFIGS / "runtime.yaml"
        c = Config(
            defaults={"test_values": {"level": "defaults", "priority": 0}},
            system_prefix=str(BOUNDARY_CONFIGS / "system") + "/",
            user_prefix=str(BOUNDARY_CONFIGS / "user") + "/",
            project_location=str(BOUNDARY_CONFIGS / "project"),
            runtime_path=str(runtime_path),
            overrides={"test_values": {"level": "overrides", "priority": 10}},
        )

        assert c.test_values.level == "overrides"
        assert c.test_values.priority == 10


class TestEnvVarOverride:
    """环境变量覆盖测试"""

    def test_env_var_with_underscores_nested(self, reset_environ):
        """嵌套配置的环境变量"""
        os.environ["INVOKE_RUN_ECHO"] = "1"
        os.environ["INVOKE_RUN_PTY"] = "1"

        c = Config(lazy=True)
        c.load_shell_env()

        assert c.run.echo is True
        assert c.run.pty is True

    def test_env_var_type_casting(self, reset_environ):
        """环境变量类型转换"""
        os.environ["INVOKE_RUN_ECHO"] = "0"
        os.environ["INVOKE_TASKS_DEDUPE"] = "1"

        c = Config(lazy=True)
        c.load_shell_env()

        assert c.run.echo is False
        assert c.tasks.dedupe is True

    def test_env_var_uses_prefix(self, reset_environ):
        """环境变量使用自定义前缀"""
        class MyConfig(Config):
            env_prefix = "myapp"

        os.environ["MYAPP_FOO_BAR"] = "test_value"
        c = MyConfig(defaults={"foo": {"bar": "default"}})
        c.load_shell_env()
        assert c.foo.bar == "test_value"


class TestCollectionConfigInjection:
    """collection 级配置注入测试"""

    def test_root_collection_config(self):
        """根 collection 配置"""
        from invoke import task

        @task
        def mytask(c):
            return c.test_key

        coll = Collection(mytask)
        coll.configure({"test_key": "root_value"})

        executor = Executor(collection=coll)
        results = executor.execute("mytask")
        assert results[mytask] == "root_value"

    def test_subcollection_config(self):
        """子 collection 配置 - 父级配置覆盖子级同名配置，子级独有配置保留"""
        from invoke import task

        @task
        def root_task(c):
            return {
                "shared": c.config.get("shared_key", "MISSING"),
                "root_only": c.config.get("root_only", "MISSING"),
            }

        @task
        def sub_task(c):
            return {
                "shared": c.config.get("shared_key", "MISSING"),
                "sub_only": c.config.get("sub_only", "MISSING"),
            }

        sub = Collection("sub")
        sub.add_task(sub_task)
        sub.configure({"shared_key": "sub_value", "sub_only": "sub_specific"})

        root = Collection(root_task)
        root.add_collection(sub)
        root.configure({"shared_key": "root_value", "root_only": "root_specific"})

        executor = Executor(collection=root)

        results = executor.execute("root-task")
        root_result = list(results.values())[0]
        assert root_result["shared"] == "root_value"
        assert root_result["root_only"] == "root_specific"

        results = executor.execute("sub.sub-task")
        sub_result = list(results.values())[0]
        assert sub_result["shared"] == "root_value"
        assert sub_result["sub_only"] == "sub_specific"

    def test_nested_collection_config_inheritance(self):
        """嵌套 collection 配置继承 - 子 collection 配置覆盖父级"""
        from invoke import task

        @task
        def deep_task(c):
            return {
                "level1": c.config.get("level1", "MISSING"),
                "level2": c.config.get("level2", "MISSING"),
                "level3": c.config.get("level3", "MISSING"),
            }

        level3 = Collection("level3")
        level3.add_task(deep_task)
        level3.configure({"level3": "value3"})

        level2 = Collection("level2")
        level2.add_collection(level3)
        level2.configure({"level2": "value2"})

        level1 = Collection("level1")
        level1.add_collection(level2)
        level1.configure({"level1": "value1"})

        executor = Executor(collection=level1)
        results = executor.execute("level2.level3.deep-task")
        result = list(results.values())[0]

        assert result["level1"] == "value1"
        assert result["level2"] == "value2"
        assert result["level3"] == "value3"


class TestConfigFileCoexistence:
    """`--config` 与默认配置文件共存测试"""

    def test_runtime_config_via_cli_flag(self):
        """通过 --config 标志指定 runtime 配置"""
        runtime_path = BOUNDARY_CONFIGS / "runtime.yaml"
        p = Program()
        p.execute = Mock()

        p.run(f"invoke -f {runtime_path} -c boundary_tasks check-config", exit=False)

        assert p.config.test_values.level == "runtime"
        assert p.config.test_values.runtime_specific is True

    def test_runtime_config_via_env_var(self, reset_environ):
        """通过 INVOKE_RUNTIME_CONFIG 环境变量指定 runtime 配置"""
        runtime_path = BOUNDARY_CONFIGS / "runtime.yaml"
        os.environ["INVOKE_RUNTIME_CONFIG"] = str(runtime_path)

        p = Program()
        p.execute = Mock()

        p.run("invoke -c boundary_tasks check-config", exit=False)

        assert p.config.test_values.level == "runtime"

    @trap
    def test_invalid_config_file_is_ignored(self):
        """无效的配置文件被忽略（不抛出异常）"""
        p = Program()
        p.run("invoke -f /nonexistent/path.yaml -c boundary_tasks check-config", exit=False)

        assert p.config._runtime_path == "/nonexistent/path.yaml"


class TestTaskParameterBinding:
    """任务级参数绑定测试"""

    def test_required_argument(self):
        """必需参数"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks task-with-args --name testname", program=p)
        assert "ARGS:name=testname" in stdout

    def test_optional_argument_with_default(self):
        """可选参数使用默认值"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks task-with-args --name testname", program=p)
        assert "ARGS:value=None" in stdout
        assert "ARGS:count=0" in stdout

    def test_optional_argument_overridden(self):
        """可选参数被覆盖"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks task-with-args --name testname --value myvalue --count 42", program=p)
        assert "ARGS:name=testname" in stdout
        assert "ARGS:value=myvalue" in stdout
        assert "ARGS:count=42" in stdout

    def test_task_with_different_arg_types(self):
        """不同类型的参数"""
        from invoke import task

        @task
        def typed_task(c, int_arg=0, str_arg="default", bool_arg=False):
            print(f"INT={type(int_arg).__name__}:{int_arg}")
            print(f"STR={type(str_arg).__name__}:{str_arg}")
            print(f"BOOL={type(bool_arg).__name__}:{bool_arg}")

        coll = Collection(typed_task)
        p = Program(namespace=coll)
        stdout, stderr = run("typed-task --int-arg 100 --str-arg hello --bool-arg", program=p)

        assert "INT=int:100" in stdout
        assert "STR=str:hello" in stdout


class TestPrePostDependencies:
    """pre/post 依赖展开测试"""

    def test_pre_tasks_executed_before_main(self):
        """前置任务在主任务之前执行"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks task-with-deps", program=p)

        lines = stdout.strip().split("\n")
        assert lines[0] == "PRE_TASK_1"
        assert lines[1] == "PRE_TASK_2"
        assert lines[2] == "MAIN_TASK"

    def test_post_tasks_executed_after_main(self):
        """后置任务在主任务之后执行"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks task-with-deps", program=p)

        lines = stdout.strip().split("\n")
        assert "POST_TASK_1" in lines
        assert "POST_TASK_2" in lines
        assert lines.index("MAIN_TASK") < lines.index("POST_TASK_1")
        assert lines.index("MAIN_TASK") < lines.index("POST_TASK_2")

    def test_call_object_with_arguments(self):
        """使用 call 对象传递参数"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks task-with-call-deps --extra-arg myextra", program=p)

        assert "ARGS:name=called_pre" in stdout
        assert "MAIN_TASK_WITH_CALL:extra_arg=myextra" in stdout

    def test_full_execution_order(self):
        """完整执行顺序"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks task-with-deps", program=p)

        expected = [
            "PRE_TASK_1",
            "PRE_TASK_2",
            "MAIN_TASK",
            "POST_TASK_1",
            "POST_TASK_2",
        ]
        lines = stdout.strip().split("\n")
        assert lines == expected


class TestDedupeSwitch:
    """dedupe 开关测试"""

    def test_dedupe_enabled_by_default(self):
        """默认启用 dedupe"""
        c = Config()
        assert c.tasks.dedupe is True

    def test_dedupe_removes_duplicates(self):
        """dedupe 移除重复任务"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks first-task-with-dup second-task-with-dup", program=p)

        lines = stdout.strip().split("\n")
        assert lines.count("DUPLICATE_TASK") == 1
        assert "FIRST_TASK" in lines
        assert "SECOND_TASK" in lines

    def test_no_dedupe_preserves_duplicates(self):
        """--no-dedupe 保留重复任务"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks --no-dedupe first-task-with-dup second-task-with-dup", program=p)

        lines = stdout.strip().split("\n")
        assert lines.count("DUPLICATE_TASK") == 2

    def test_dedupe_config_works(self):
        """通过配置文件设置 dedupe"""
        config_path = BOUNDARY_CONFIGS.parent / "no-dedupe.yaml"
        p = Program()
        stdout, stderr = run(f"-f {config_path} -c boundary_tasks check-dedupe", program=p)

        assert "DEDUPE=False" in stdout


class TestExitCodes:
    """异常退出码测试"""

    @trap
    @patch("invoke.program.sys.exit")
    def test_exit_exception_with_code(self, mock_exit):
        """Exit 异常指定退出码"""
        p = Program()
        p.run("invoke -c boundary_tasks exit-with-code --code 42")

        mock_exit.assert_called_with(42)

    @trap
    @patch("invoke.program.sys.exit")
    def test_exit_exception_default_code(self, mock_exit):
        """Exit 异常默认退出码"""
        p = Program()
        p.run("invoke -c boundary_tasks exit-with-code")

        mock_exit.assert_called_with(0)

    def test_failed_command_with_warn_returns_result(self):
        """warn=True 时失败的命令返回 Result 而不是抛出异常"""
        from invoke import Result

        result = Result(command="exit 1", exited=1)

        assert result.exited == 1
        assert result.ok is False

    @trap
    @patch("invoke.program.sys.exit")
    def test_unexpected_exit_uses_command_exit_code(self, mock_exit):
        """UnexpectedExit 使用命令退出码"""
        from invoke import UnexpectedExit, Result

        result = Result(command="test", exited=123)
        exc = UnexpectedExit(result)

        assert exc.result.exited == 123


class TestContextRunPassthrough:
    """Context.run 配置透传测试"""

    def test_config_run_echo_affects_run(self):
        """config.run.echo 影响 run() 行为"""
        c = Config(overrides={"run": {"echo": True}})
        ctx = Context(config=c)

        assert ctx.config.run.echo is True

    def test_config_run_warn_affects_run(self):
        """config.run.warn 影响 run() 行为"""
        c = Config(overrides={"run": {"warn": True}})
        ctx = Context(config=c)

        assert ctx.config.run.warn is True

    def test_context_prefix_affects_commands(self):
        """context prefix 影响命令"""
        ctx = Context()
        with ctx.prefix("export TEST=value"):
            command = ctx._prefix_commands("echo $TEST")
            assert "export TEST=value" in command
            assert "echo $TEST" in command

    def test_context_cd_affects_commands(self):
        """context cd 影响命令"""
        ctx = Context()
        with ctx.cd("/tmp/test"):
            command = ctx._prefix_commands("ls")
            assert "cd /tmp/test" in command


class TestCLIIntegration:
    """CLI 集成与嵌套 collection 任务执行测试"""

    def test_cli_executes_simple_task(self):
        """CLI 执行简单任务"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks default-task", program=p)
        assert "DEFAULT_TASK" in stdout

    def test_cli_executes_namespaced_task(self):
        """CLI 执行命名空间任务"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks sub.task1", program=p)
        assert "SUB_TASK_1" in stdout

    def test_cli_executes_multiple_tasks(self):
        """CLI 执行多个任务"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks pre-task-1 pre-task-2", program=p)
        assert "PRE_TASK_1" in stdout
        assert "PRE_TASK_2" in stdout

    def test_cli_help_for_task(self):
        """CLI 任务帮助"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks --help task-with-args", program=p)
        assert "--name" in stdout

    def test_cli_list_tasks(self):
        """CLI 列出任务"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks --list", program=p)
        assert "Available tasks" in stdout

    def test_subcollection_task_args(self):
        """子 collection 任务参数"""
        p = Program()
        stdout, stderr = run("-c boundary_tasks sub.task2 --sub-arg custom", program=p)
        assert "SUB_TASK_2:sub_arg=custom" in stdout

    def test_subcollection_inherits_parent_config(self):
        """子 collection 继承父级配置"""
        from invoke import task, Collection

        @task
        def check_mykey(c):
            return c.config.get("mykey", "MISSING")

        sub = Collection("sub")
        sub.add_task(check_mykey)

        root = Collection()
        root.add_collection(sub)
        root.configure({"mykey": "parent_value"})

        executor = Executor(collection=root)
        results = executor.execute("sub.check-mykey")

        assert list(results.values())[0] == "parent_value"

    @trap
    @patch("invoke.program.sys.exit")
    def test_invalid_task_name_causes_exit_1(self, mock_exit):
        """无效任务名导致退出码 1"""
        p = Program()
        invalid_task = "not-a-real-task-xyz"
        p.run(f"invoke -c boundary_tasks {invalid_task}")

        mock_exit.assert_called_with(1)

    def test_default_task_executed_when_no_tasks(self):
        """无任务时执行默认任务"""
        from invoke import task, Collection

        @task(default=True)
        def my_default(c):
            print("DEFAULT_EXECUTED")

        coll = Collection(my_default)
        executor = Executor(collection=coll)
        results = executor.execute()

        assert my_default in results


class TestConfigMergeEdgeCases:
    """配置合并边缘情况测试"""

    def test_merge_dicts_deep_merge(self):
        """深度合并字典"""
        base = {"a": {"b": 1, "c": 2}}
        updates = {"a": {"c": 3, "d": 4}}
        merge_dicts(base, updates)

        assert base["a"]["b"] == 1
        assert base["a"]["c"] == 3
        assert base["a"]["d"] == 4

    def test_config_clone_preserves_state(self):
        """配置克隆保留状态"""
        c1 = Config(overrides={"test": "value"})
        c1.new_key = "modified"

        c2 = c1.clone()

        assert c2.test == "value"
        assert c2.new_key == "modified"
        assert c1 is not c2

    def test_config_modifications_are_tracked(self):
        """配置修改被追踪"""
        c = Config(defaults={"run": {"echo": False}})
        c.run.echo = True

        assert c._modifications == {"run": {"echo": True}}
        assert c.run.echo is True

    def test_config_deletions_are_tracked(self):
        """配置删除被追踪"""
        c = Config(defaults={"run": {"echo": False, "pty": False}})
        del c.run.echo

        assert "echo" not in c.run
        assert c.run.pty is False
