"""
Phase 4.8.1 Provider-Neutral Reasoning Abstraction (Deterministic-First)
-------------------------------------------------------------------------
- Default mode: `LLM_PROVIDER_MODE=disabled`.
- External providers NEVER receive requests when disabled.
- All business-critical numbers remain deterministic; reasoning only summarizes
  structured findings and hypotheses with transparent provenance.
- Defends against prompt injection by wrapping untrusted business text in
  explicit data boundaries and validating every output via strict Pydantic V2.
- Logs every invocation attempt to `llm_call_ledger` for full observability.
"""
import time
import uuid
from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.models.intelligence import LLMCallLedger


class ReasoningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(..., min_length=2, max_length=80)
    objective: str = Field(..., min_length=2, max_length=1000)
    findings: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    conflicts: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    evidence_count: int = Field(0, ge=0)
    investigation_id: Optional[int] = None
    outlet_id: Optional[int] = None


class ReasoningResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    provider_name: str
    model_name: str
    mode: str  # deterministic | external
    used_external_llm: bool
    summary: str
    key_observations: list[str] = Field(default_factory=list)
    hypotheses: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0


def wrap_untrusted_data(label: str, text: str) -> str:
    """Delimit untrusted DB strings so future LLM prompts treat them strictly as data."""
    safe = (text or "").replace("</untrusted_data>", "[/untrusted_data]")
    return f'<untrusted_data label="{label}">{safe}</untrusted_data>'


class ReasoningProvider(ABC):
    provider_name: str
    model_name: str
    mode: str

    @abstractmethod
    def synthesize(self, request: ReasoningRequest) -> ReasoningResponse:
        """Produce a structured, schema-validated reasoning summary."""


class DeterministicReasoningProvider(ReasoningProvider):
    """
    Template- and rule-based deterministic synthesis provider.
    Explicitly reports `used_external_llm=False` — never claims LLM output.
    """
    provider_name = "deterministic_local"
    model_name = "rule-synthesis-v1"
    mode = "deterministic"

    def synthesize(self, request: ReasoningRequest) -> ReasoningResponse:
        t0 = time.perf_counter()
        findings = request.findings
        conflicts = request.conflicts

        sev_order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
        ranked = sorted(findings, key=lambda f: sev_order.get(str(f.get("severity", "info")), 9))
        agents = sorted({str(f.get("agent_key", "unknown")) for f in findings})
        high_sev = [f for f in ranked if f.get("severity") in ("critical", "high")]

        observations = [
            f"[{str(f.get('severity', 'info')).upper()}] {f.get('agent_key', 'agent')}: {f.get('summary', '')}"
            for f in ranked[:6]
        ]
        hypotheses: list[str] = []
        for f in ranked[:6]:
            for h in (f.get("hypotheses") or []):
                h_str = str(h).strip()
                if h_str and h_str not in hypotheses:
                    hypotheses.append(h_str)

        if not findings:
            summary = (
                f"Deterministic review for '{request.objective}' found no significant anomalies "
                f"across {request.evidence_count} evidence record(s). No external LLM was invoked."
            )
        else:
            summary = (
                f"Deterministic synthesis across {len(agents)} agent(s) ({', '.join(agents)}) produced "
                f"{len(findings)} finding(s) ({len(high_sev)} high/critical) backed by "
                f"{request.evidence_count} traceable evidence item(s)"
                f"{f' and detected {len(conflicts)} cross-agent conflict(s)' if conflicts else ''}. "
                f"Generated locally via rule-based synthesis (external LLM disabled)."
            )

        limitations = [
            "Generated using deterministic rule-based synthesis (no external LLM was called).",
            "Correlated findings across agents do not establish direct causal proof without controlled evaluation.",
        ]
        if request.evidence_count == 0:
            limitations.append("Zero persisted evidence records linked to this synthesis request.")

        latency = round((time.perf_counter() - t0) * 1000, 2)
        return ReasoningResponse(
            provider_name=self.provider_name,
            model_name=self.model_name,
            mode=self.mode,
            used_external_llm=False,
            summary=summary,
            key_observations=observations,
            hypotheses=hypotheses[:8],
            limitations=limitations,
            prompt_tokens=0,
            completion_tokens=0,
            latency_ms=latency,
        )


class DisabledExternalProviderError(RuntimeError):
    """Raised if code attempts to invoke an external LLM while disabled."""


class ProviderFactory:
    """
    Factory enforcing `LLM_PROVIDER_MODE=disabled` by default.
    Never silently calls a remote API or fabricates external responses.
    """

    @staticmethod
    def status() -> dict[str, Any]:
        configured_mode = (settings.LLM_PROVIDER_MODE or "disabled").lower()
        external_enabled = configured_mode == "external" and bool(settings.LLM_PROVIDER_NAME != "none")
        return {
            "llm_provider_mode": configured_mode,
            "active_provider": "deterministic_local" if not external_enabled else settings.LLM_PROVIDER_NAME,
            "active_model": "rule-synthesis-v1" if not external_enabled else (settings.LLM_MODEL_NAME or "unconfigured"),
            "external_llm_enabled": False,  # no external HTTP adapter activated in this deployment
            "fallback_mode": "deterministic_local",
            "timeout_seconds": int(settings.LLM_TIMEOUT_SECONDS),
            "max_retries": int(settings.LLM_MAX_RETRIES),
            "daily_token_budget": int(settings.LLM_DAILY_TOKEN_BUDGET),
            "status_label": (
                "Deterministic mode — external LLM disabled"
                if configured_mode != "external"
                else "External LLM requested but no paid adapter installed — using deterministic fallback"
            ),
        }

    @staticmethod
    def get_provider() -> ReasoningProvider:
        # Always deterministic until an audited external adapter is explicitly registered & funded.
        return DeterministicReasoningProvider()

    @staticmethod
    def synthesize_and_record(
        db: Session,
        request: ReasoningRequest,
        *,
        require_external: bool = False,
    ) -> ReasoningResponse:
        configured_mode = (settings.LLM_PROVIDER_MODE or "disabled").lower()
        if require_external and configured_mode != "external":
            db.add(LLMCallLedger(
                call_id=uuid.uuid4().hex,
                investigation_id=request.investigation_id,
                outlet_id=request.outlet_id,
                provider_name=settings.LLM_PROVIDER_NAME or "none",
                model_name=settings.LLM_MODEL_NAME or "none",
                mode="disabled",
                purpose=request.purpose,
                status="blocked_disabled",
                error_code="llm_disabled",
            ))
            db.flush()
            raise DisabledExternalProviderError("External LLM requests are disabled (LLM_PROVIDER_MODE=disabled).")

        provider = ProviderFactory.get_provider()
        resp = provider.synthesize(request)
        ledger_status = "fallback_deterministic" if configured_mode == "external" else "succeeded"
        db.add(LLMCallLedger(
            call_id=uuid.uuid4().hex,
            investigation_id=request.investigation_id,
            outlet_id=request.outlet_id,
            provider_name=resp.provider_name,
            model_name=resp.model_name,
            mode=resp.mode,
            purpose=request.purpose,
            status=ledger_status,
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
            estimated_cost_usd=Decimal("0.000000"),
            latency_ms=Decimal(str(resp.latency_ms)),
        ))
        db.flush()
        return resp
