from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
from django.utils import timezone

from studio.models import AgentExecution, ExecutionStatus, ProductionProject
from studio.security import redact_sensitive_text


@dataclass
class AgentContext:
    project: ProductionProject
    stage: str
    input_payload: dict[str, Any] = field(default_factory=dict)
    celery_task_id: str = ""
    retry_count: int = 0


@dataclass
class AgentResult:
    success: bool
    output_payload: dict[str, Any] = field(default_factory=dict)
    validation_score: float | None = None
    generated_files: list[str] = field(default_factory=list)
    logs: str = ""
    error_message: str = ""


class PhaseNotImplementedError(NotImplementedError):
    """Raised when an agent belongs to a future development phase."""


class BaseAgent(ABC):
    """Base class for all 13 Midnight Echo AI Studio agents."""

    name: str = "BaseAgent"
    stage: str = ""
    provider_name: str = ""
    target_phase: int = 1
    description: str = ""

    @abstractmethod
    def run(self, context: AgentContext) -> AgentResult:
        """Execute the agent's core responsibility."""

    def execute_with_tracking(self, context: AgentContext) -> AgentResult:
        """Execute the agent while persisting an AgentExecution audit record."""
        execution = AgentExecution.objects.create(
            project=context.project,
            agent_name=self.name,
            stage=context.stage,
            status=ExecutionStatus.RUNNING,
            celery_task_id=context.celery_task_id,
            input_payload=context.input_payload,
            started_at=timezone.now(),
            retry_count=context.retry_count,
        )
        try:
            result = self.run(context)
            execution.status = ExecutionStatus.COMPLETED if result.success else ExecutionStatus.FAILED
            execution.output_payload = result.output_payload
            execution.validation_score = result.validation_score
            execution.generated_files = result.generated_files
            execution.execution_logs = redact_sensitive_text(result.logs)
            execution.error_message = redact_sensitive_text(result.error_message)
            execution.completed_at = timezone.now()
            execution.save()
            return result
        except Exception as exc:
            redacted = redact_sensitive_text(str(exc))
            execution.status = ExecutionStatus.FAILED
            execution.error_message = redacted
            execution.execution_logs = redact_sensitive_text(f"{self.name} raised {type(exc).__name__}: {redacted}")
            execution.completed_at = timezone.now()
            execution.save()
            raise
