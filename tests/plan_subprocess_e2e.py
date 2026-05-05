"""
真实 CLI 端到端测试：使用 subprocess 调用 python -m invoke

在临时目录中创建 tasks.py、invoke.yaml 和独立 plans 目录，
通过 subprocess 调用真实的 CLI 命令验证执行计划功能。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


def _run_invoke(args, cwd, env=None):
    """
    使用 subprocess 调用 python -m invoke 命令
    
    返回: (stdout, stderr, returncode)
    """
    if env is None:
        env = os.environ.copy()
    
    env["PYTHONPATH"] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    
    cmd = [sys.executable, "-m", "invoke"] + args
    
    result = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )
    
    return result.stdout, result.stderr, result.returncode


def _create_test_env():
    """创建临时测试环境：临时目录 + tasks.py + invoke.yaml + plans 目录"""
    temp_dir = tempfile.mkdtemp()
    plans_dir = os.path.join(temp_dir, "invoke_plans")
    os.makedirs(plans_dir)

    tasks_py_content = '''
from invoke import task

@task
def hello(c, name="world"):
    """一个简单的 hello 任务"""
    msg = f"Hello, {name}!"
    print(msg)

@task
def goodbye(c):
    """goodbye 任务"""
    print("Goodbye!")

@task
def fail_task(c):
    """会抛出异常的任务"""
    raise ValueError("This task intentionally fails")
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


class SubprocessCLIE2E_:
    """使用 subprocess 调用真实 CLI 的端到端测试"""

    def setup_method(self):
        self.temp_dir, self.plans_dir = _create_test_env()

    def teardown_method(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_save_plan_saves_execution_via_cli(self):
        """inv --save-plan 通过真实 CLI 成功保存执行计划"""
        stdout, stderr, returncode = _run_invoke(
            ["hello", "--name", "cli_test", "--save-plan", "cli_plan1"],
            self.temp_dir,
        )

        assert "Hello, cli_test!" in stdout, f"stdout: {stdout}, stderr: {stderr}"
        assert returncode == 0, f"stderr: {stderr}"

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1, f"计划文件列表: {plan_files}"

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert plan_data["name"] == "cli_plan1"
        assert len(plan_data["tasks"]) == 1
        assert plan_data["tasks"][0]["name"] == "hello"
        assert plan_data["tasks"][0]["kwargs"] == {"name": "cli_test"}

    def test_plan_replay_executes_saved_tasks_via_cli(self):
        """inv --plan 通过真实 CLI 重放已保存的执行计划"""
        _run_invoke(
            ["hello", "--name", "replay_me", "--save-plan", "replay_plan"],
            self.temp_dir,
        )

        stdout, stderr, returncode = _run_invoke(
            ["--plan", "replay_plan"],
            self.temp_dir,
        )

        assert "Hello, replay_me!" in stdout, f"stdout: {stdout}, stderr: {stderr}"
        assert returncode == 0

    def test_plan_replay_preserves_arguments_via_cli(self):
        """重放时通过真实 CLI 保留原始参数"""
        _run_invoke(
            ["hello", "--name", "bob", "--save-plan", "arg_plan"],
            self.temp_dir,
        )

        stdout, stderr, returncode = _run_invoke(
            ["--plan", "arg_plan"],
            self.temp_dir,
        )

        assert "Hello, bob!" in stdout
        assert "Hello, world!" not in stdout
        assert returncode == 0

    def test_list_plans_shows_saved_plans_via_cli(self):
        """inv --list-plans 通过真实 CLI 显示已保存的计划列表"""
        _run_invoke(
            ["hello", "--save-plan", "plan_a"],
            self.temp_dir,
        )
        _run_invoke(
            ["goodbye", "--save-plan", "plan_b"],
            self.temp_dir,
        )

        stdout, stderr, returncode = _run_invoke(
            ["--list-plans"],
            self.temp_dir,
        )

        assert returncode == 0, f"stderr: {stderr}"
        assert "plan_a" in stdout or "plan_b" in stdout, f"stdout: {stdout}"

    def test_save_plan_with_description_via_cli(self):
        """inv --plan-desc 通过真实 CLI 保存自定义描述"""
        stdout, stderr, returncode = _run_invoke(
            ["hello", "--save-plan", "desc_plan", "--plan-desc", "my_cli_description"],
            self.temp_dir,
        )

        assert returncode == 0, f"stderr: {stderr}"

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert plan_data["description"] == "my_cli_description"

    def test_failed_task_does_not_save_plan_via_cli(self):
        """失败的任务通过真实 CLI 不保存执行计划"""
        stdout, stderr, returncode = _run_invoke(
            ["fail_task", "--save-plan", "should_not_save"],
            self.temp_dir,
        )

        assert returncode != 0, f"失败任务应该返回非零退出码"

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 0, f"计划文件不应该被保存，但发现: {plan_files}"

    def test_no_plan_args_normal_execution_via_cli(self):
        """没有计划参数时通过真实 CLI 正常执行"""
        stdout, stderr, returncode = _run_invoke(
            ["hello", "--name", "normal"],
            self.temp_dir,
        )

        assert "Hello, normal!" in stdout
        assert returncode == 0

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 0

    def test_multiple_tasks_in_plan_via_cli(self):
        """多个任务通过真实 CLI 保存到执行计划"""
        stdout, stderr, returncode = _run_invoke(
            ["hello", "--name", "first", "goodbye", "--save-plan", "multi_plan"],
            self.temp_dir,
        )

        assert returncode == 0, f"stderr: {stderr}"
        assert "Hello, first!" in stdout
        assert "Goodbye!" in stdout

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert len(plan_data["tasks"]) == 2
        task_names = [t["name"] for t in plan_data["tasks"]]
        assert "hello" in task_names
        assert "goodbye" in task_names

    def test_record_flag_without_save_via_cli(self):
        """--record 标志通过真实 CLI 记录但不保存"""
        stdout, stderr, returncode = _run_invoke(
            ["hello", "--name", "recordme", "--record"],
            self.temp_dir,
        )

        assert "Hello, recordme!" in stdout
        assert returncode == 0

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 0

    def test_diff_plan_via_cli(self):
        """inv --diff-plan 通过真实 CLI 显示环境差异"""
        _run_invoke(
            ["hello", "--save-plan", "diff_test_plan"],
            self.temp_dir,
        )

        env = os.environ.copy()
        env["INVOKE_TEST_DIFF_VAR"] = "new_value"

        stdout, stderr, returncode = _run_invoke(
            ["--diff-plan", "diff_test_plan"],
            self.temp_dir,
            env=env,
        )

        assert returncode == 0, f"stderr: {stderr}"


class PlanDescriptionPersistSubprocess_:
    """--plan-desc 描述持久化测试（subprocess 版本）"""

    def setup_method(self):
        self.temp_dir, self.plans_dir = _create_test_env()

    def teardown_method(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_description_saved_in_plan_file_via_cli(self):
        """描述通过真实 CLI 保存在计划文件中"""
        _run_invoke(
            ["hello", "--save-plan", "desc_persist", "--plan-desc", "simple_desc"],
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert plan_data["description"] == "simple_desc"

    def test_no_desc_flag_gives_empty_description_via_cli(self):
        """不使用 --plan-desc 通过真实 CLI 得到空描述"""
        _run_invoke(
            ["hello", "--save-plan", "no_desc"],
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 1

        plan_path = os.path.join(self.plans_dir, plan_files[0])
        with open(plan_path, "r") as f:
            plan_data = json.load(f)

        assert plan_data["description"] == ""


class FailedExecutionDoesntSaveSubprocess_:
    """失败任务不保存测试（subprocess 版本）"""

    def setup_method(self):
        self.temp_dir, self.plans_dir = _create_test_env()

    def teardown_method(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_exception_prevents_plan_save_via_cli(self):
        """异常通过真实 CLI 阻止计划保存"""
        _run_invoke(
            ["fail_task", "--save-plan", "exception_plan"],
            self.temp_dir,
        )

        plan_files = os.listdir(self.plans_dir)
        assert len(plan_files) == 0


class NormalExecutionUnchangedSubprocess_:
    """无计划参数时原执行路径不变测试（subprocess 版本）"""

    def setup_method(self):
        self.temp_dir, self.plans_dir = _create_test_env()

    def teardown_method(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_task_execution_works_normally_via_cli(self):
        """任务执行通过真实 CLI 正常工作"""
        stdout, stderr, returncode = _run_invoke(
            ["hello", "--name", "normal"],
            self.temp_dir,
        )

        assert "Hello, normal!" in stdout
        assert returncode == 0

    def test_multiple_tasks_execution_via_cli(self):
        """多个任务执行通过真实 CLI 正常工作"""
        stdout, stderr, returncode = _run_invoke(
            ["hello", "--name", "multi", "goodbye"],
            self.temp_dir,
        )

        assert "Hello, multi!" in stdout
        assert "Goodbye!" in stdout
        assert returncode == 0

    def test_task_with_kwargs_via_cli(self):
        """带参数的任务通过真实 CLI 正常工作"""
        stdout, stderr, returncode = _run_invoke(
            ["hello", "--name=kwargs_test"],
            self.temp_dir,
        )

        assert "Hello, kwargs_test!" in stdout
        assert returncode == 0
