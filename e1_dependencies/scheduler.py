"""Task status orchestration, claiming, and dependency resolution."""

from collections import deque

from e1_dependencies.models import Task, TaskExecutionResult, TaskStatus
from e1_dependencies.repository import TaskRepository


class TaskScheduler:
    """Coordinate task transitions using the persistent repository.

    Parent updates and dependent evaluation use separate repository
    transactions. If the process stops between them, reconcile_waiting_tasks
    retries the release or failure propagation after restart. RUNNING tasks
    are deliberately not reset; production recovery would require worker
    leases, heartbeats, and execution reconciliation.
    """

    def __init__(self, repository: TaskRepository) -> None:
        self.repository = repository

    def claim_task(self, task_id: str) -> Task | None:
        """Claim a task only if it is still READY."""
        return self.repository.claim_task(task_id)

    def complete_task(
        self,
        task_id: str,
        execution_result: TaskExecutionResult,
    ) -> Task:
        """Record accepted completion and evaluate children for release."""
        task = self.repository.complete_task(task_id, execution_result)
        self.evaluate_dependents(task_id)
        return task

    def fail_task(self, task_id: str, error_message: str) -> Task:
        """Mark a running task FAILED and block its waiting descendants."""
        task = self.repository.transition_task(
            task_id,
            TaskStatus.FAILED,
            error_message=error_message,
        )
        self.evaluate_dependents(task_id)
        return task

    def cancel_task(self, task_id: str) -> Task:
        """Cancel a waiting or ready task and block its waiting descendants."""
        task = self.repository.transition_task(
            task_id,
            TaskStatus.CANCELLED,
            error_message="Task cancelled by scheduler",
        )
        self.evaluate_dependents(task_id)
        return task

    def evaluate_dependents(self, task_id: str) -> list[Task]:
        """Resolve direct children, recursively propagating any new blocks."""
        if self.repository.get_task(task_id) is None:
            raise ValueError(f"Task does not exist: {task_id}")

        updated: list[Task] = []
        pending = deque([task_id])
        visited = {task_id}
        while pending:
            parent_id = pending.popleft()
            for dependent in self.repository.get_dependents(parent_id):
                if dependent.status is not TaskStatus.WAITING:
                    continue

                resolved = self.repository.evaluate_waiting_task(dependent.task_id)
                if resolved is None or resolved.status is TaskStatus.WAITING:
                    continue

                updated.append(resolved)
                if resolved.status is TaskStatus.BLOCKED and resolved.task_id not in visited:
                    visited.add(resolved.task_id)
                    pending.append(resolved.task_id)

        return updated

    def reconcile_waiting_tasks(self) -> list[Task]:
        """Re-evaluate persisted WAITING tasks after interruption or restart."""
        updated: list[Task] = []
        updated_ids: set[str] = set()
        for task in self.repository.list_waiting_tasks():
            if task.task_id in updated_ids:
                continue
            current = self.repository.get_task(task.task_id)
            if current is None or current.status is not TaskStatus.WAITING:
                continue

            resolved = self.repository.evaluate_waiting_task(task.task_id)
            if resolved is None or resolved.status is TaskStatus.WAITING:
                continue
            if resolved.task_id not in updated_ids:
                updated.append(resolved)
                updated_ids.add(resolved.task_id)
            if resolved.status is TaskStatus.BLOCKED:
                for dependent in self.evaluate_dependents(resolved.task_id):
                    if dependent.task_id not in updated_ids:
                        updated.append(dependent)
                        updated_ids.add(dependent.task_id)
        return updated
