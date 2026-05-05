from invoke import task


@task
def hello(c):
    print("Hello from test task!")


@task
def echo(c, message="default message"):
    print(f"Echo: {message}")


@task
def fail_task(c):
    raise Exception("This task is designed to fail")


@task(pre=[hello])
def with_pre(c):
    print("Task with pre-task")
