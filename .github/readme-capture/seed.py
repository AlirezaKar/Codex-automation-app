import time

from core.config_manager import Config
from database.connection import Database
from database.models import Execution, ExecutionEvent, Project, Schedule, Task

config = Config()
database = Database(config.db_path)
database.migrate()
now = time.time()
with database.transaction(write=True) as session:
    project = Project(id="sample-storefront", path="/tmp/sample-storefront",
                      name="Sample Storefront", base_branch="main")
    session.add(project)
    session.flush()
    session.add(Schedule(
        name="Weekday test review", project_id=project.id,
        prompt="Review the latest test results and summarize any failures.",
        recurrence="cron", expression="0 9 * * 1-5", timezone="UTC",
        next_due_at=now + 86400, grace_seconds=900,
    ))
    for name, mode, state in [
        ("Summarize recent changes", "manual", "PENDING"),
        ("Review the test suite", "manual", "SUCCEEDED"),
    ]:
        task = Task(name=name, project_id=project.id, prompt="Summarize the sample project.",
                    status=state, execution_mode=mode)
        session.add(task)
        session.flush()
        if state == "SUCCEEDED":
            snapshot = {"name": name, "project": {"name": project.name, "id": project.id}}
            execution = Execution(task_id=task.id, status=state, snapshot=snapshot,
                                  created_at=now - 410, end_time=now - 360, exit_code=0)
            session.add(execution)
            session.flush()
            session.add(ExecutionEvent(execution_id=execution.id, event_type="output",
                                       payload={"text": "Sample run: 18 tests passed."}))
