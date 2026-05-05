from invoke import task, call, Collection


@task
def check_config(c, key=None):
    """检查配置值"""
    if key:
        value = c.config.get(key, "NOT_FOUND")
        print(f"CONFIG:{key}={value}")
    else:
        print(f"CONFIG:test_values={c.config.get('test_values', {})}")
    return c.config.get('test_values', {})


@task
def check_run_config(c):
    """检查 run 配置"""
    print(f"RUN:echo={c.config.run.echo}")
    print(f"RUN:pty={c.config.run.pty}")
    print(f"RUN:warn={c.config.run.warn}")
    print(f"RUN:dry={c.config.run.dry}")
    print(f"RUN:hide={c.config.run.hide}")
    return {
        'echo': c.config.run.echo,
        'pty': c.config.run.pty,
        'warn': c.config.run.warn,
        'dry': c.config.run.dry,
        'hide': c.config.run.hide,
    }


@task
def task_with_args(c, name, value=None, count=0):
    """带有参数的任务"""
    print(f"ARGS:name={name}")
    print(f"ARGS:value={value}")
    print(f"ARGS:count={count}")
    return {'name': name, 'value': value, 'count': count}


@task
def pre_task_1(c):
    """前置任务1"""
    print("PRE_TASK_1")


@task
def pre_task_2(c):
    """前置任务2"""
    print("PRE_TASK_2")


@task
def post_task_1(c):
    """后置任务1"""
    print("POST_TASK_1")


@task
def post_task_2(c):
    """后置任务2"""
    print("POST_TASK_2")


@task(pre=[pre_task_1, pre_task_2], post=[post_task_1, post_task_2])
def task_with_deps(c):
    """带有前后置依赖的任务"""
    print("MAIN_TASK")


@task(pre=[call(task_with_args, name="called_pre")])
def task_with_call_deps(c, extra_arg=None):
    """使用 call 对象的依赖"""
    print(f"MAIN_TASK_WITH_CALL:extra_arg={extra_arg}")


@task
def duplicate_me(c):
    """会被重复调用的任务"""
    print("DUPLICATE_TASK")


@task(pre=[duplicate_me])
def first_task_with_dup(c):
    """第一个包含重复任务的任务"""
    print("FIRST_TASK")


@task(pre=[duplicate_me])
def second_task_with_dup(c):
    """第二个包含重复任务的任务"""
    print("SECOND_TASK")


@task
def exit_with_code(c, code=0):
    """使用指定退出码退出"""
    from invoke.exceptions import Exit
    raise Exit(code=int(code))


@task
def fail_command(c, hide=False):
    """执行失败的命令"""
    hide_val = "both" if hide else None
    result = c.run("exit 1", warn=True, hide=hide_val)
    print(f"EXIT_CODE={result.exited}")
    return result


@task
def check_dedupe(c):
    """检查 dedupe 配置"""
    print(f"DEDUPE={c.config.tasks.dedupe}")
    return c.config.tasks.dedupe


@task
def run_with_config(c, cmd="echo hello"):
    """使用 Context.run 执行命令，测试配置透传"""
    result = c.run(cmd, warn=True)
    print(f"CMD_EXIT={result.exited}")
    return result


@task
def nested_task_caller(c):
    """调用嵌套 collection 的任务"""
    from invoke import Context
    print("NESTED_CALLER_START")
    print("NESTED_CALLER_END")


sub_ns = Collection('sub')


@task
def sub_task_1(c):
    """子命名空间任务1"""
    print(f"SUB_TASK_1:config={c.config.get('test_values', {})}")


@task
def sub_task_2(c, sub_arg="default"):
    """子命名空间任务2"""
    print(f"SUB_TASK_2:sub_arg={sub_arg}")


sub_ns.add_task(sub_task_1, 'task1')
sub_ns.add_task(sub_task_2, 'task2')
sub_ns.configure({'test_values': {'level': 'sub_collection', 'priority': 0}})


@task(default=True)
def default_task(c):
    """默认任务"""
    print("DEFAULT_TASK")


ns = Collection(
    check_config,
    check_run_config,
    task_with_args,
    pre_task_1,
    pre_task_2,
    post_task_1,
    post_task_2,
    task_with_deps,
    task_with_call_deps,
    duplicate_me,
    first_task_with_dup,
    second_task_with_dup,
    exit_with_code,
    fail_command,
    check_dedupe,
    run_with_config,
    nested_task_caller,
    default_task,
    sub=sub_ns,
)
ns.configure({'test_values': {'level': 'root_collection', 'priority': 0}})
