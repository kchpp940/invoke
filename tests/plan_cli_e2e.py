"""
CLI 端到端测试：执行计划功能

使用临时目录创建 tasks.py 和独立计划目录，通过 Program.run() 实际运行 CLI 命令，
验证执行计划功能的端到端行为。
"""
import json
import os
import sys
import tempfile
import shutil
from pathlib import Path
from unittest.mock import patch, PropertyMock

import pytest
import yaml

from invoke import (
    Collection,
    Config,
    Program,
    Task,
)
from pytest_relaxed import trap


pytestmark = pytest.mark.usefixtures("integration")


def _create_temp_test_env():
    """创建临时测试环境：临时目录 + tasks.py + 计划目录 + 配置文件"""
    temp_dir = tempfile.mkdtemp()
    plans_dir = os.path.join(temp_dir, "invoke_plans")
    os.makedirs(plans_dir)

    tasks_py_content = '''
from invoke import task

execution_log = []

@task
def hello(c, name="world"):
    """一个简单的 hello 任务"""
    msg = f"Hello, {name}!"
    execution_log.append(("hello", name))
    print(msg)

@task
def goodbye(c):
    """goodbye 任务"""
    execution_log.append(("goodbye",))
    print("Goodbye!")

@task(pre=[hello])
def with_pre(c):
    """带有 pre 依赖的任务"""
    execution_log.append(("with_pre",))
    print("With pre executed")

@task
def fail_task(c):
    """会抛出异常的任务"""
    execution_log.append(("fail_task",))
    raise ValueError("This task intentionally fails")

@task
def capture_config(c):
    """捕获配置的任务"""
    execution_log.append(("capture_config", c.config.run.echo if hasattr(c.config, "run") else None))
'''

    tasks_py_path = os.path.join(temp_dir, "tasks.py")
    with open(tasks_py_path, "w") as f:
        f.write(tasks_py_content)

    invoke_yaml_content = f"""
plans:
  directory: {plans_dir}
"""
    invoke_yaml_path = os.path.join(temp_dir, "invoke.yaml")
    with open(invoke_yaml_path, "w") as f:
        f.write(invoke_yaml_content)

    return temp_dir, plans_dir


@trap
def _run_program(invocation, cwd):
    """在指定目录运行 invoke 命令，使用 Program.run()"""
    old_cwd = os.getcwd()
    old_path = sys.path.copy()

    try:
        os.chdir(cwd)
        if cwd not in sys.path:
            sys.path.insert(0, cwd)

        p = Program()
        p.run(f"invoke {invocation}", exit=False)

        return sys.stdout.getvalue(), sys.stderr.getvalue()
    finally:
        os.chdir(old_cwd)
        sys.path = old_path


class PlanCLIE2E_:
    """执行计划 CLI 端到端测试"""

    def setup_method(self):
        self.temp_dir, self.plans_dir = _create_temp_test_env()

    def teardown_method(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_save_plan_saves_execution(self):
        """inv --save-plan 应该成功保存执行计划"""
        stdout, stderr = _run_program(
            "hello --name test --save-plan my_first_plan",
            self.temp_dir,
        )

        assert "Hello, test!" in stdout, f"stdout: {stdout}, stderr: {stderr}"

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1, f"预期1个计划文件，实际: {plan_files}"

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert plan_data["name"] == "my_first_plan"
        assert len(plan_data["tasks"]) == 1
        assert plan_data["tasks"][0]["name"] == "hello"

    def test_plan_replay_executes_saved_tasks(self):
        """inv --plan 应该重放已保存的执行计划"""
        _run_program(
            "hello --name alice --save-plan replay_me",
            self.temp_dir,
        )

        stdout, stderr = _run_program(
            "--plan replay_me",
            self.temp_dir,
        )

        assert "Hello, alice!" in stdout, f"stdout: {stdout}, stderr: {stderr}"

    def test_plan_replay_preserves_arguments(self):
        """重放时应该保留原始参数"""
        _run_program(
            "hello --name bob --save-plan arg_test",
            self.temp_dir,
        )

        stdout, stderr = _run_program(
            "--plan arg_test",
            self.temp_dir,
        )

        assert "Hello, bob!" in stdout
        assert "Hello, world!" not in stdout

    def test_list_plans_shows_saved_plans(self):
        """inv --list-plans 应该显示已保存的计划列表"""
        _run_program(
            "hello --save-plan plan1",
            self.temp_dir,
        )
        _run_program(
            "goodbye --save-plan plan2",
            self.temp_dir,
        )

        stdout, stderr = _run_program(
            "--list-plans",
            self.temp_dir,
        )

        assert "plan1" in stdout or "plan2" in stdout, f"stdout: {stdout}, stderr: {stderr}"

    def test_save_plan_with_custom_description(self):
        """inv --plan-desc 应该保存自定义描述"""
        _run_program(
            "hello --name charlie --save-plan desc_test --plan-desc mydesc",
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1, f"计划文件列表: {plan_files}"

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert plan_data["description"] == "mydesc"

    def test_failed_task_does_not_save_plan(self):
        """失败的任务不应该保存执行计划"""
        stdout, stderr = _run_program(
            "fail_task --save-plan should_not_save",
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 0, f"计划文件不应该被保存，但发现: {plan_files}"

    def test_no_plan_args_normal_execution(self):
        """没有计划参数时应该正常执行"""
        stdout, stderr = _run_program(
            "hello --name dave",
            self.temp_dir,
        )

        assert "Hello, dave!" in stdout

    def test_multiple_tasks_in_plan(self):
        """执行计划应该保存多个任务"""
        _run_program(
            "hello --name first goodbye --save-plan multi_task",
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert len(plan_data["tasks"]) == 2
        task_names = [t["name"] for t in plan_data["tasks"]]
        assert "hello" in task_names
        assert "goodbye" in task_names

    def test_record_flag_without_save(self):
        """--record 标志应该记录但不保存"""
        stdout, stderr = _run_program(
            "hello --name recordme --record",
            self.temp_dir,
        )

        assert "Hello, recordme!" in stdout

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 0


class PlanDescriptionPersist_:
    """--plan-desc 描述持久化测试"""

    def setup_method(self):
        self.temp_dir, self.plans_dir = _create_temp_test_env()

    def teardown_method(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_description_saved_in_plan_file(self):
        """描述应该保存在计划文件中"""
        desc = "simple_desc"
        _run_program(
            f"hello --save-plan desc_persist --plan-desc {desc}",
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1, f"计划文件列表: {plan_files}"

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert plan_data["description"] == desc

    def test_no_desc_flag_gives_empty_description(self):
        """不使用 --plan-desc 应该得到空描述"""
        _run_program(
            "hello --save-plan no_desc",
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert plan_data["description"] == ""


class FailedExecutionDoesntSave_:
    """失败任务不保存测试"""

    def setup_method(self):
        self.temp_dir, self.plans_dir = _create_temp_test_env()

    def teardown_method(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_exception_prevents_plan_save(self):
        """异常应该阻止计划保存"""
        _run_program(
            "fail_task --save-plan exception_plan",
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 0


class NormalExecutionUnchanged_:
    """无计划参数时原执行路径不变测试"""

    def setup_method(self):
        self.temp_dir, self.plans_dir = _create_temp_test_env()

    def teardown_method(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_task_execution_works_normally(self):
        """任务执行应该正常工作"""
        stdout, stderr = _run_program(
            "hello --name normal",
            self.temp_dir,
        )

        assert "Hello, normal!" in stdout

    def test_multiple_tasks_execution(self):
        """多个任务执行应该正常工作"""
        stdout, stderr = _run_program(
            "hello --name multi goodbye",
            self.temp_dir,
        )

        assert "Hello, multi!" in stdout
        assert "Goodbye!" in stdout

    def test_task_with_kwargs(self):
        """带参数的任务应该正常工作"""
        stdout, stderr = _run_program(
            "hello --name=kwargs_test",
            self.temp_dir,
        )

        assert "Hello, kwargs_test!" in stdout
