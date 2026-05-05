import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Dict,
    List,
    Optional,
    Tuple,
    Union,
)

from .exceptions import Exit
from .util import debug

if TYPE_CHECKING:
    from .config import Config
    from .tasks import Task


@dataclass
class TaskExecutionProfile:
    name: str
    called_as: str
    args: Tuple[Any, ...]
    kwargs: Dict[str, Any]
    start_time: float
    end_time: float
    exit_status: int
    dependencies: List[str] = field(default_factory=list)
    config_snapshot: Dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time


@dataclass
class ExecutionPlan:
    name: str
    created_at: str
    tasks: List[Dict[str, Any]]
    config_sources: Dict[str, str]
    environment: Dict[str, str]
    original_args: List[str]
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExecutionPlan":
        return cls(
            name=data["name"],
            created_at=data["created_at"],
            tasks=data["tasks"],
            config_sources=data["config_sources"],
            environment=data["environment"],
            original_args=data["original_args"],
            description=data.get("description", ""),
        )


class PlanManager:
    def __init__(self, config: Optional["Config"] = None):
        self.config = config
        self._plans_dir: Optional[Path] = None

    def _get_plans_directory(self) -> Path:
        if self.config is not None:
            plans_dir = self.config.get("plans", {}).get("directory")
            if plans_dir:
                path = Path(plans_dir).expanduser()
                try:
                    path.mkdir(parents=True, exist_ok=True)
                    return path
                except Exception as e:
                    raise Exit(
                        "Cannot create plans directory at {}: {}".format(
                            plans_dir, e
                        )
                    )
        plans_dir = Path.home() / ".invoke" / "plans"
        try:
            plans_dir.mkdir(parents=True, exist_ok=True)
        except PermissionError as e:
            raise Exit(
                "Permission denied: cannot create plans directory at {}. "
                "Please configure a custom directory using the 'plans.directory' config option.".format(
                    plans_dir
                )
            )
        except Exception as e:
            raise Exit("Cannot create plans directory: {}".format(e))
        return plans_dir

    @property
    def plans_dir(self) -> Path:
        if self._plans_dir is None:
            self._plans_dir = self._get_plans_directory()
        return self._plans_dir

    def _plan_path(self, name: str) -> Path:
        return self.plans_dir / f"{name}.json"

    def list_plans(self) -> List[str]:
        try:
            plans = []
            for path in self.plans_dir.glob("*.json"):
                plans.append(path.stem)
            return sorted(plans)
        except Exception:
            return []

    def save_plan(
        self,
        name: str,
        tasks: List[Dict[str, Any]],
        config_sources: Dict[str, str],
        environment: Dict[str, str],
        original_args: List[str],
        description: str = "",
    ) -> ExecutionPlan:
        plan = ExecutionPlan(
            name=name,
            created_at=datetime.now().isoformat(),
            tasks=tasks,
            config_sources=config_sources,
            environment=environment,
            original_args=original_args,
            description=description,
        )
        path = self._plan_path(name)
        with open(path, "w") as f:
            json.dump(plan.to_dict(), f, indent=2, default=str)
        debug(f"Saved execution plan '{name}' to {path}")
        return plan

    def load_plan(self, name: str) -> Optional[ExecutionPlan]:
        try:
            path = self._plan_path(name)
            if not path.exists():
                return None
            with open(path, "r") as f:
                data = json.load(f)
            return ExecutionPlan.from_dict(data)
        except Exception:
            return None

    def delete_plan(self, name: str) -> bool:
        try:
            path = self._plan_path(name)
            if path.exists():
                path.unlink()
                debug(f"Deleted execution plan '{name}'")
                return True
            return False
        except Exception:
            return False


class ExecutionRecorder:
    def __init__(self, config: Optional["Config"] = None):
        self.config = config
        self.task_profiles: List[TaskExecutionProfile] = []
        self._current_profile: Optional[TaskExecutionProfile] = None
        self._plan_manager: Optional[PlanManager] = None

    @property
    def plan_manager(self) -> PlanManager:
        if self._plan_manager is None:
            self._plan_manager = PlanManager(self.config)
        return self._plan_manager

    def start_task(
        self,
        task: "Task",
        called_as: str,
        args: Tuple[Any, ...],
        kwargs: Dict[str, Any],
        dependencies: Optional[List[str]] = None,
    ) -> None:
        profile = TaskExecutionProfile(
            name=task.name,
            called_as=called_as,
            args=args,
            kwargs=kwargs,
            start_time=time.time(),
            end_time=0.0,
            exit_status=0,
            dependencies=dependencies or [],
            config_snapshot=self._capture_config_snapshot(),
        )
        self._current_profile = profile
        debug(f"Started recording execution for task: {task.name}")

    def end_task(self, exit_status: int = 0) -> None:
        if self._current_profile is not None:
            self._current_profile.end_time = time.time()
            self._current_profile.exit_status = exit_status
            self.task_profiles.append(self._current_profile)
            debug(
                f"Finished recording task '{self._current_profile.name}' "
                f"with exit status {exit_status}"
            )
            self._current_profile = None

    def _capture_config_snapshot(self) -> Dict[str, Any]:
        if self.config is None:
            return {}
        snapshot: Dict[str, Any] = {}
        for key in ["run", "sudo", "tasks"]:
            if key in self.config:
                snapshot[key] = self._make_serializable(self.config[key])
        return snapshot

    def _make_serializable(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: self._make_serializable(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self._make_serializable(item) for item in obj]
        elif isinstance(obj, (str, int, float, bool, type(None))):
            return obj
        else:
            return str(obj)

    def get_config_sources(self) -> Dict[str, str]:
        sources: Dict[str, str] = {}
        if self.config is not None:
            if hasattr(self.config, "_system_path") and self.config._system_path:
                sources["system"] = str(self.config._system_path)
            if hasattr(self.config, "_user_path") and self.config._user_path:
                sources["user"] = str(self.config._user_path)
            if hasattr(self.config, "_project_path") and self.config._project_path:
                sources["project"] = str(self.config._project_path)
            if hasattr(self.config, "_runtime_path") and self.config._runtime_path:
                sources["runtime"] = str(self.config._runtime_path)
        return sources

    def get_environment_snapshot(self) -> Dict[str, str]:
        env: Dict[str, str] = {}
        invoke_vars = [k for k in os.environ if k.startswith("INVOKE_")]
        for var in invoke_vars:
            env[var] = os.environ[var]
        env["PYTHON_VERSION"] = sys.version
        env["PLATFORM"] = sys.platform
        return env

    def save_as_plan(
        self,
        name: str,
        original_args: List[str],
        description: str = "",
    ) -> ExecutionPlan:
        tasks_data = []
        for profile in self.task_profiles:
            task_data = {
                "name": profile.name,
                "called_as": profile.called_as,
                "args": profile.args,
                "kwargs": profile.kwargs,
                "dependencies": profile.dependencies,
                "config_snapshot": profile.config_snapshot,
            }
            tasks_data.append(task_data)

        return self.plan_manager.save_plan(
            name=name,
            tasks=tasks_data,
            config_sources=self.get_config_sources(),
            environment=self.get_environment_snapshot(),
            original_args=original_args,
            description=description,
        )

    def was_successful(self) -> bool:
        return all(p.exit_status == 0 for p in self.task_profiles)


class EnvironmentComparator:
    @staticmethod
    def compare_configs(
        plan_config: Dict[str, Any], current_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        differences: Dict[str, Any] = {
            "added": [],
            "removed": [],
            "modified": [],
        }
        plan_keys = set(plan_config.keys())
        current_keys = set(current_config.keys())

        differences["added"] = list(current_keys - plan_keys)
        differences["removed"] = list(plan_keys - current_keys)

        for key in plan_keys & current_keys:
            plan_val = plan_config.get(key)
            current_val = current_config.get(key)
            if plan_val != current_val:
                differences["modified"].append(
                    {
                        "key": key,
                        "plan_value": plan_val,
                        "current_value": current_val,
                    }
                )

        return differences

    @staticmethod
    def compare_environments(
        plan_env: Dict[str, str], current_env: Dict[str, str]
    ) -> Dict[str, Any]:
        differences: Dict[str, Any] = {
            "added": [],
            "removed": [],
            "modified": [],
        }
        plan_keys = set(plan_env.keys())
        current_keys = set(current_env.keys())

        differences["added"] = list(current_keys - plan_keys)
        differences["removed"] = list(plan_keys - current_keys)

        for key in plan_keys & current_keys:
            if plan_env[key] != current_env[key]:
                differences["modified"].append(
                    {
                        "key": key,
                        "plan_value": plan_env[key],
                        "current_value": current_env[key],
                    }
                )

        return differences

    @classmethod
    def compare_plan_with_current(
        cls,
        plan: ExecutionPlan,
        current_config: Optional["Config"] = None,
    ) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "config_differences": {},
            "env_differences": {},
            "task_differences": [],
        }

        if current_config is not None:
            recorder = ExecutionRecorder(current_config)
            current_config_snapshot = recorder._capture_config_snapshot()
            result["config_differences"] = cls.compare_configs(
                cls._extract_task_configs(plan), current_config_snapshot
            )
            result["env_differences"] = cls.compare_environments(
                plan.environment, recorder.get_environment_snapshot()
            )

        result["has_differences"] = (
            result["config_differences"].get("added")
            or result["config_differences"].get("removed")
            or result["config_differences"].get("modified")
            or result["env_differences"].get("added")
            or result["env_differences"].get("removed")
            or result["env_differences"].get("modified")
        )

        return result

    @staticmethod
    def _extract_task_configs(plan: ExecutionPlan) -> Dict[str, Any]:
        configs: Dict[str, Any] = {}
        for task in plan.tasks:
            if "config_snapshot" in task:
                configs[task["name"]] = task["config_snapshot"]
        return configs


def format_diff_report(differences: Dict[str, Any]) -> str:
    lines = []
    lines.append("=" * 60)
    lines.append("Environment Differences Report")
    lines.append("=" * 60)

    config = differences.get("config_differences", {})
    if config.get("added"):
        lines.append("\n[Config - Added Keys]")
        for key in config["added"]:
            lines.append(f"  + {key}")

    if config.get("removed"):
        lines.append("\n[Config - Removed Keys]")
        for key in config["removed"]:
            lines.append(f"  - {key}")

    if config.get("modified"):
        lines.append("\n[Config - Modified Values]")
        for mod in config["modified"]:
            lines.append(f"  * {mod['key']}:")
            lines.append(f"    Plan:    {mod['plan_value']}")
            lines.append(f"    Current: {mod['current_value']}")

    env = differences.get("env_differences", {})
    if env.get("added"):
        lines.append("\n[Environment - Added Variables]")
        for key in env["added"]:
            lines.append(f"  + {key}")

    if env.get("removed"):
        lines.append("\n[Environment - Removed Variables]")
        for key in env["removed"]:
            lines.append(f"  - {key}")

    if env.get("modified"):
        lines.append("\n[Environment - Modified Values]")
        for mod in env["modified"]:
            lines.append(f"  * {mod['key']}:")
            lines.append(f"    Plan:    {mod['plan_value']}")
            lines.append(f"    Current: {mod['current_value']}")

    if not differences.get("has_differences"):
        lines.append("\nNo differences found - environments match.")

    lines.append("\n" + "=" * 60)
    return "\n".join(lines)
