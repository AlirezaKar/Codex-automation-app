from datetime import datetime, timedelta, timezone

from core.config_manager import Config
from database.connection import Database
from database.models import Execution, ExecutionEvent, Project, Schedule, Task

config = Config()
database = Database(config.db_path)
database.migrate()
now = datetime.now(timezone.utc)
next_run = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
while next_run.weekday() > 4:
    next_run += timedelta(days=1)
with database.transaction(write=True) as session:
    project = Project(id="sample-storefront", path="/tmp/sample-storefront",
                      name="Sample Storefront", base_branch="main")
    session.add(project)
    session.flush()
    session.add(Schedule(
        name="Weekday test review", project_id=project.id,
        prompt="Review the latest test results and summarize any failures.",
        recurrence="cron", expression="0 9 * * 1-5", timezone="UTC",
        next_due_at=next_run.timestamp(), grace_seconds=900,
    ))
    for name, mode, state in [
        ("Summarize recent changes", "manual", "PENDING"),
        ("Review the test suite", "manual", "COMPLETED"),
    ]:
        task = Task(name=name, project_id=project.id, prompt="Summarize the sample project.",
                    status=state, execution_mode=mode)
        session.add(task)
        session.flush()
        if state == "COMPLETED":
            snapshot = {"name": name, "project": {"name": project.name, "id": project.id}}
            execution = Execution(task_id=task.id, status=state, snapshot=snapshot,
                                  created_at=now.timestamp() - 410,
                                  end_time=now.timestamp() - 360, exit_code=0)
            session.add(execution)
            session.flush()
            session.add(ExecutionEvent(execution_id=execution.id, event_type="output",
                                       payload={"text": "Sample run: 18 tests passed."}))
