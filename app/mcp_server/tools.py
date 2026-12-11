import warnings
from datetime import datetime
from typing import Annotated, Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_serializer
from pydantic.json_schema import PydanticJsonSchemaWarning
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.core.tokens import SCOPE_TASKS_READ, SCOPE_TASKS_WRITE
from app.crud.tasks import (
    create_task,
    delete_task,
    get_task,
    list_tags,
    list_tasks,
    update_task,
    update_task_status,
)
from app.mcp_server.auth import McpActor, current_actor
from app.models.pomodoro import PomodoroSession, PomodoroType
from app.models.task import Task, TaskPriority, TaskStatus
from app.schemas.tasks import TagCount, TaskCreate, TaskRead, TaskUpdate
from app.utils.forms import normalize_tags

warnings.filterwarnings(
    "ignore",
    message=r"Default value .* is not JSON serializable",
    category=PydanticJsonSchemaWarning,
)

_READ = ToolAnnotations(read_only_hint=True)
_UPDATE = ToolAnnotations(idempotent_hint=True)
_MOVE = ToolAnnotations(idempotent_hint=True)
_DELETE = ToolAnnotations(destructive_hint=True)


class _Unset:
    """Marks an omitted argument. None is a value the client sent on purpose."""


_UNSET: Any = _Unset()

_DATE_HINT = "ISO 8601, время обязательно, без пояса это Europe/Moscow"
_DEADLINE_HINT = f"Ставить только для срочного. {_DATE_HINT}. null снимает дедлайн"


class PomodoroSummary(BaseModel):
    sessions: int
    minutes: int


class TaskDetail(TaskRead):
    pomodoro: PomodoroSummary | None = None

    @model_serializer(mode="wrap")
    def _hide_empty_pomodoro(self, handler):
        data = handler(self)
        if data.get("pomodoro") is None:
            data.pop("pomodoro", None)
        return data


class TaskListResult(BaseModel):
    tasks: list[TaskRead]
    total: int


class TagListResult(BaseModel):
    tags: list[TagCount]


class DeleteTaskResult(BaseModel):
    deleted: bool
    task: TaskRead | None = None
    message: str | None = None
    task_id: int | None = None
    title: str | None = None

    @model_serializer(mode="wrap")
    def _drop_empty(self, handler):
        data = handler(self)
        return {key: value for key, value in data.items() if value is not None}


def register_tools(server: MCPServer) -> None:
    specs = (
        (list_tasks_tool, "list_tasks", _READ),
        (get_task_tool, "get_task", _READ),
        (create_task_tool, "create_task", None),
        (update_task_tool, "update_task", _UPDATE),
        (move_task_tool, "move_task", _MOVE),
        (delete_task_tool, "delete_task", _DELETE),
        (list_tags_tool, "list_tags", _READ),
    )
    for fn, name, annotations in specs:
        server.add_tool(fn, name=name, description=fn.__doc__, annotations=annotations)
    _forbid_extra_arguments(server)


def _forbid_extra_arguments(server: MCPServer) -> None:
    """The SDK schema allows unknown fields. The spec for these tools does not."""
    for tool in server._tool_manager.list_tools():
        model = tool.fn_metadata.arg_model
        model.model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)
        model.model_rebuild(force=True)
        tool.parameters = model.model_json_schema(by_alias=True)


def _require(scope: str) -> McpActor:
    actor = current_actor()
    if actor is None:
        raise ToolError("Нет авторизации")
    if scope not in actor.scopes:
        raise ToolError(f"Недостаточно прав: нужен scope {scope}")
    return actor


def _missing(task_id: int) -> ToolError:
    return ToolError(f"Задача {task_id} не найдена")


def _validation_message(exc: ValidationError) -> str:
    error = exc.errors()[0]
    location = ".".join(str(part) for part in error["loc"])
    message = error["msg"]
    return f"{location}: {message}" if location else message


def _task_detail(task: Task, pomodoro: PomodoroSummary | None = None) -> TaskDetail:
    data = TaskRead.model_validate(task).model_dump()
    if pomodoro is not None:
        data["pomodoro"] = pomodoro
    return TaskDetail.model_validate(data)


def _pomodoro_summary(db: Session, user_id: int, task_id: int) -> PomodoroSummary:
    rows = list(
        db.scalars(
            select(PomodoroSession).where(
                PomodoroSession.user_id == user_id,
                PomodoroSession.task_id == task_id,
                PomodoroSession.session_type == PomodoroType.WORK,
                PomodoroSession.completed.is_(True),
            )
        ).all()
    )
    return PomodoroSummary(sessions=len(rows), minutes=sum(row.duration_minutes for row in rows))


async def list_tasks_tool(
    status: Annotated[
        list[TaskStatus] | None,
        Field(description="Колонки канбана: todo, in_progress, done. Пусто — все."),
    ] = None,
    tag: str | None = None,
    priority: TaskPriority | None = None,
    deadline_before: Annotated[datetime | None, Field(description=_DATE_HINT)] = None,
    deadline_after: Annotated[datetime | None, Field(description=_DATE_HINT)] = None,
    overdue: Annotated[bool | None, Field(description="Только просроченные и не выполненные")] = None,
    has_deadline: bool | None = None,
    q: Annotated[str | None, Field(description="Поиск по названию и описанию")] = None,
    limit: Annotated[int, Field(ge=1, le=200)] = 100,
    offset: Annotated[int, Field(ge=0)] = 0,
) -> TaskListResult:
    """Список задач текущего пользователя. Статусы: todo, in_progress, done. Даты фильтров — ISO 8601, время обязательно, без пояса это Europe/Moscow."""
    user_id = _require(SCOPE_TASKS_READ).user_id
    return await anyio.to_thread.run_sync(
        lambda: _list_tasks(
            user_id,
            status,
            tag,
            priority,
            deadline_before,
            deadline_after,
            overdue,
            has_deadline,
            q,
            limit,
            offset,
        )
    )


def _list_tasks(
    user_id: int,
    status: list[TaskStatus] | None,
    tag: str | None,
    priority: TaskPriority | None,
    deadline_before: datetime | None,
    deadline_after: datetime | None,
    overdue: bool | None,
    has_deadline: bool | None,
    q: str | None,
    limit: int,
    offset: int,
) -> TaskListResult:
    db = SessionLocal()
    try:
        tasks, total = list_tasks(
            db,
            user_id,
            statuses=status,
            tag=tag,
            priority=priority,
            deadline_before=deadline_before,
            deadline_after=deadline_after,
            overdue=overdue,
            has_deadline=has_deadline,
            q=q,
            limit=limit,
            offset=offset,
        )
        return TaskListResult(tasks=[TaskRead.model_validate(task) for task in tasks], total=total)
    finally:
        db.close()


async def get_task_tool(
    task_id: int,
    include_pomodoro: bool = False,
) -> TaskDetail:
    """Одна задача текущего пользователя. include_pomodoro добавляет число завершённых рабочих сессий и сумму их минут (перерывы не считаются). Чужая задача не возвращается."""
    user_id = _require(SCOPE_TASKS_READ).user_id
    return await anyio.to_thread.run_sync(lambda: _get_task(user_id, task_id, include_pomodoro))


def _get_task(user_id: int, task_id: int, include_pomodoro: bool) -> TaskDetail:
    db = SessionLocal()
    try:
        task = get_task(db, user_id, task_id)
        if task is None:
            raise _missing(task_id)
        summary = _pomodoro_summary(db, user_id, task_id) if include_pomodoro else None
        return _task_detail(task, summary)
    finally:
        db.close()


async def create_task_tool(
    title: Annotated[str, Field(min_length=1, max_length=200)],
    description: str | None = None,
    status: TaskStatus = TaskStatus.TODO,
    priority: TaskPriority = TaskPriority.MEDIUM,
    deadline: Annotated[datetime | None, Field(description=_DEADLINE_HINT)] = None,
    tags: list[str] | None = None,
) -> TaskRead:
    """Создать задачу. Статусы: todo, in_progress, done. Приоритеты: low, medium, high. deadline — ISO 8601, время обязательно, без пояса это Europe/Moscow. Дедлайн ставить только для срочного."""
    user_id = _require(SCOPE_TASKS_WRITE).user_id
    return await anyio.to_thread.run_sync(
        lambda: _create_task(user_id, title, description, status, priority, deadline, tags or [])
    )


def _create_task(
    user_id: int,
    title: str,
    description: str | None,
    status: TaskStatus,
    priority: TaskPriority,
    deadline: datetime | None,
    tags: list[str],
) -> TaskRead:
    db = SessionLocal()
    try:
        try:
            payload = TaskCreate(
                title=title,
                description=description,
                status=status,
                priority=priority,
                deadline=deadline,
                tags=tags,
            )
        except ValidationError as exc:
            raise ToolError(_validation_message(exc)) from exc
        task = create_task(db, user_id, payload)
        return TaskRead.model_validate(task)
    finally:
        db.close()


async def update_task_tool(
    task_id: int,
    title: Annotated[str, Field(min_length=1, max_length=200)] = _UNSET,
    description: str | None = _UNSET,
    priority: TaskPriority = _UNSET,
    deadline: Annotated[datetime | None, Field(description=_DEADLINE_HINT)] = _UNSET,
    tags: Annotated[list[str], Field(description="Полностью заменяет список тегов")] = _UNSET,
    add_tags: list[str] = _UNSET,
    remove_tags: list[str] = _UNSET,
) -> TaskRead:
    """Изменить поля задачи, кроме статуса: для переноса есть move_task. deadline — ISO 8601, без пояса это Europe/Moscow, null снимает дедлайн. Дедлайн ставить только для срочного. tags заменяет список целиком. add_tags и remove_tags меняют список. tags вместе с add_tags или remove_tags передавать нельзя."""
    user_id = _require(SCOPE_TASKS_WRITE).user_id
    return await anyio.to_thread.run_sync(
        lambda: _update_task(
            user_id,
            task_id,
            title,
            description,
            priority,
            deadline,
            tags,
            add_tags,
            remove_tags,
        )
    )


def _update_task(
    user_id: int,
    task_id: int,
    title: Any,
    description: Any,
    priority: Any,
    deadline: Any,
    tags: Any,
    add_tags: Any,
    remove_tags: Any,
) -> TaskRead:
    tags_sent = tags is not _UNSET
    edits_sent = add_tags is not _UNSET or remove_tags is not _UNSET
    if tags_sent and edits_sent:
        raise ToolError("Нельзя передавать tags вместе с add_tags или remove_tags")

    db = SessionLocal()
    try:
        task = get_task(db, user_id, task_id)
        if task is None:
            raise _missing(task_id)
        changes: dict[str, Any] = {}
        if title is not _UNSET:
            changes["title"] = title
        if description is not _UNSET:
            changes["description"] = description
        if priority is not _UNSET:
            changes["priority"] = priority
        if deadline is not _UNSET:
            changes["deadline"] = deadline
        if tags_sent:
            changes["tags"] = tags
        elif edits_sent:
            current = normalize_tags(task.tags or [])
            if add_tags is not _UNSET:
                current = normalize_tags([*current, *add_tags])
            if remove_tags is not _UNSET:
                drop = {tag.casefold() for tag in normalize_tags(remove_tags)}
                current = [tag for tag in current if tag.casefold() not in drop]
            changes["tags"] = current
        if not changes:
            return TaskRead.model_validate(task)
        try:
            patch = TaskUpdate(**changes)
        except ValidationError as exc:
            raise ToolError(_validation_message(exc)) from exc
        updated = update_task(db, task, patch)
        return TaskRead.model_validate(updated)
    finally:
        db.close()


async def move_task_tool(
    task_id: int,
    status: Annotated[TaskStatus, Field(description="Колонка: todo, in_progress или done")],
    position: Annotated[int | None, Field(ge=1, description="Позиция в колонке, пусто — в конец")] = None,
) -> TaskRead:
    """Перенести задачу в колонку todo, in_progress или done. position от 1, пусто — в конец колонки. Выполненная задача: status=done."""
    user_id = _require(SCOPE_TASKS_WRITE).user_id
    return await anyio.to_thread.run_sync(lambda: _move_task(user_id, task_id, status, position))


def _move_task(user_id: int, task_id: int, status: TaskStatus, position: int | None) -> TaskRead:
    db = SessionLocal()
    try:
        task = get_task(db, user_id, task_id)
        if task is None:
            raise _missing(task_id)
        moved = update_task_status(db, task, status, position)
        return TaskRead.model_validate(moved)
    finally:
        db.close()


async def delete_task_tool(task_id: int, confirm: bool = False) -> DeleteTaskResult:
    """Удалить задачу. Без confirm=true ничего не удаляется: в ответе задача и просьба подтвердить вызов с confirm=true."""
    user_id = _require(SCOPE_TASKS_WRITE).user_id
    return await anyio.to_thread.run_sync(lambda: _delete_task(user_id, task_id, confirm))


def _delete_task(user_id: int, task_id: int, confirm: bool) -> DeleteTaskResult:
    db = SessionLocal()
    try:
        task = get_task(db, user_id, task_id)
        if task is None:
            raise _missing(task_id)
        if not confirm:
            return DeleteTaskResult(
                deleted=False,
                task=TaskRead.model_validate(task),
                message="Подтвердите удаление: вызовите delete_task с confirm=true",
            )
        title = task.title
        deleted_id = task.id
        delete_task(db, task)
        return DeleteTaskResult(deleted=True, task_id=deleted_id, title=title)
    finally:
        db.close()


async def list_tags_tool() -> TagListResult:
    """Теги текущего пользователя и число задач с каждым тегом."""
    user_id = _require(SCOPE_TASKS_READ).user_id
    return await anyio.to_thread.run_sync(lambda: _list_tags(user_id))


def _list_tags(user_id: int) -> TagListResult:
    db = SessionLocal()
    try:
        return TagListResult(tags=list_tags(db, user_id))
    finally:
        db.close()
