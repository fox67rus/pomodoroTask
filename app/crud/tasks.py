from collections.abc import Sequence
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.timeutils import assume_utc, to_utc
from app.models.task import Task, TaskPriority, TaskStatus
from app.schemas.tasks import TaskCreate, TaskUpdate
from app.utils.forms import normalize_tags


def list_tasks(
    db: Session,
    user_id: int,
    *,
    statuses: Sequence[TaskStatus] | None = None,
    tag: str | None = None,
    priority: TaskPriority | None = None,
    deadline_before: datetime | None = None,
    deadline_after: datetime | None = None,
    overdue: bool | None = None,
    has_deadline: bool | None = None,
    q: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[Task], int]:
    stmt = select(Task).where(Task.user_id == user_id)
    if statuses:
        stmt = stmt.where(Task.status.in_(list(statuses)))
    if priority is not None:
        stmt = stmt.where(Task.priority == priority)
    if has_deadline is True:
        stmt = stmt.where(Task.deadline.is_not(None))
    elif has_deadline is False:
        stmt = stmt.where(Task.deadline.is_(None))
    stmt = stmt.order_by(Task.status, Task.position, Task.created_at.desc())
    rows = list(db.scalars(stmt).all())

    if deadline_before is not None:
        bound = to_utc(deadline_before)
        rows = [task for task in rows if task.deadline is not None and assume_utc(task.deadline) <= bound]
    if deadline_after is not None:
        bound = to_utc(deadline_after)
        rows = [task for task in rows if task.deadline is not None and assume_utc(task.deadline) >= bound]
    if overdue is not None:
        now = datetime.now(timezone.utc)
        rows = [task for task in rows if _is_overdue(task, now) is overdue]
    needle = q.strip().casefold() if q else ""
    if needle:
        rows = [task for task in rows if _matches_query(task, needle)]
    tag_key = tag.strip().casefold() if tag else ""
    if tag_key:
        rows = [task for task in rows if _has_tag(task, tag_key)]

    total = len(rows)
    if offset:
        rows = rows[offset:]
    if limit is not None:
        rows = rows[:limit]
    return rows, total


def list_tasks_by_status(db: Session, user_id: int, status: TaskStatus) -> Sequence[Task]:
    stmt = (
        select(Task)
        .where(Task.user_id == user_id, Task.status == status)
        .order_by(Task.position, Task.created_at.desc())
    )
    return db.scalars(stmt).all()


def get_task(db: Session, user_id: int, task_id: int) -> Task | None:
    return db.scalar(select(Task).where(Task.id == task_id, Task.user_id == user_id))


def create_task(db: Session, user_id: int, task_in: TaskCreate) -> Task:
    task = Task(
        user_id=user_id,
        position=next_position(db, user_id, task_in.status),
        **task_in.model_dump(),
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def update_task(db: Session, task: Task, task_in: TaskUpdate) -> Task:
    changes = task_in.model_dump(exclude_unset=True)
    new_status = changes.get("status")
    if new_status is not None and new_status != task.status:
        changes["position"] = next_position(db, task.user_id, new_status)
    for field, value in changes.items():
        setattr(task, field, value)
    db.commit()
    db.refresh(task)
    return task


def update_task_status(db: Session, task: Task, status: TaskStatus, position: int | None = None) -> Task:
    if position is None:
        position = next_position(db, task.user_id, status)
    task.status = status
    task.position = position
    db.commit()
    db.refresh(task)
    return task


def delete_task(db: Session, task: Task) -> None:
    db.delete(task)
    db.commit()


def list_tags(db: Session, user_id: int) -> list[dict[str, str | int]]:
    tasks = db.scalars(select(Task).where(Task.user_id == user_id).order_by(Task.id)).all()
    counts: dict[str, tuple[str, int]] = {}
    for task in tasks:
        for tag in normalize_tags(task.tags or []):
            key = tag.casefold()
            display, count = counts.get(key, (tag, 0))
            counts[key] = (display, count + 1)
    items = [{"tag": display, "count": count} for display, count in counts.values()]
    items.sort(key=lambda item: (-int(item["count"]), str(item["tag"]).casefold()))
    return items


def dashboard_stats(db: Session, user_id: int) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    tasks = db.scalars(select(Task).where(Task.user_id == user_id)).all()
    done = sum(task.status == TaskStatus.DONE for task in tasks)
    overdue = sum(_is_overdue(task, now) for task in tasks)
    return {"done": done, "overdue": overdue}


def next_position(db: Session, user_id: int, status: TaskStatus) -> int:
    max_position = db.scalar(
        select(func.max(Task.position)).where(Task.user_id == user_id, Task.status == status)
    )
    return (max_position or 0) + 1


def _is_overdue(task: Task, now: datetime) -> bool:
    if task.deadline is None or task.status == TaskStatus.DONE:
        return False
    return assume_utc(task.deadline) < now


def _matches_query(task: Task, needle: str) -> bool:
    if needle in task.title.casefold():
        return True
    return bool(task.description) and needle in task.description.casefold()


def _has_tag(task: Task, key: str) -> bool:
    return any(tag.casefold() == key for tag in normalize_tags(task.tags or []))
