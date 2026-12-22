from sqlalchemy import select

from database.models import Delivery, Notification, Project, Setting, Workflow, WorkflowStep
from test_scheduling import observe, snapshot
from database.models import utcnow


def message(identifier, text, chat_id=1234, chat_type="private"):
    return {"update_id": identifier, "message": {"text": text, "chat": {"id": chat_id, "type": chat_type}}}


def test_read_only_commands_are_private_and_deduplicated(runtime):
    observe(runtime, snapshot(10, int(utcnow()) + 500))
    with runtime.db.transaction(write=True) as db:
        db.add(Setting(key="runtime", value={"telegram_enabled": True, "telegram_chat_id": "1234"}))
        db.add(Project(id="test", name="Test", path="test", base_branch="main"))
        db.flush()
        workflow = Workflow(project_id="test", name="Build")
        db.add(workflow)
        db.flush()
        db.add(WorkflowStep(workflow_id=workflow.id, position=0, name="Review", prompt="Private prompt body"))
    for data in (
        message(1, "/quota", chat_id=9000),
        message(2, "/quota", chat_type="group"),
        message(3, "/quota"),
        message(3, "/quota"),
        message(4, "/reset"),
        message(5, "/queue"),
        message(6, "/workflows"),
        message(7, f"/workflow {workflow.id}"),
        message(8, "/run"),
    ):
        runtime.telegram.accept("test_cursor", data)
    with runtime.db.transaction() as db:
        replies = [event.message for event in db.scalars(select(Notification).order_by(Notification.id))]
        assert len(replies) == 5
        assert "90% remaining" in replies[0]
        assert "Observed" in replies[1]
        assert "Active and queued" in replies[2]
        assert "Build" in replies[3]
        assert "Review" in replies[4] and "Private prompt body" not in replies[4]
        assert {item.destination for item in db.scalars(select(Delivery))} == {"1234"}
        assert db.get(Setting, "test_cursor").value == {"offset": 9}
