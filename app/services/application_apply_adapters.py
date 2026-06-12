from __future__ import annotations

from dataclasses import dataclass

from app.models import Job
from app.services.user_jobs import is_job_assigned_to_active_user


@dataclass(frozen=True)
class ApplyAdapterContext:
    job_id: int
    title: str
    source: str
    url: str


@dataclass(frozen=True)
class ApplyAdapterResult:
    adapter_id: str
    mode: str
    manual_confirmation_required: bool
    can_auto_submit: bool
    next_url: str
    proof_type: str


class ManualWebApplyAdapter:
    adapter_id = "manual_web"
    mode = "assisted"

    def can_handle(self, url: str) -> bool:
        clean = str(url or "").strip().lower()
        return clean.startswith(("http://", "https://"))

    def prepare(self, context: ApplyAdapterContext) -> ApplyAdapterResult:
        return ApplyAdapterResult(
            adapter_id=self.adapter_id,
            mode=self.mode,
            manual_confirmation_required=True,
            can_auto_submit=False,
            next_url=context.url,
            proof_type="manual_confirmation",
        )

    def run_until_submit(self, context: ApplyAdapterContext) -> ApplyAdapterResult:
        return self.prepare(context)

    def collect_proof(self, context: ApplyAdapterContext) -> dict:
        return {
            "job_id": context.job_id,
            "proof_type": "manual_confirmation",
            "url": context.url,
        }


_ADAPTERS = (ManualWebApplyAdapter(),)


def prepare_apply_adapter_context(db, *, job_id: int) -> ApplyAdapterResult | None:
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job or not is_job_assigned_to_active_user(db, job_id=job_id):
        return None
    context = ApplyAdapterContext(
        job_id=int(job.id),
        title=str(job.title or ""),
        source=str(job.source or ""),
        url=str(job.url or ""),
    )
    for adapter in _ADAPTERS:
        if adapter.can_handle(context.url):
            return adapter.run_until_submit(context)
    return None
