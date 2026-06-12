from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Integer,
    String,
    Text,
    Float,
    DateTime,
    ForeignKey,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


PIPELINE_STATUS_NEW = "new"
PIPELINE_STATUS_ENRICHED = "enriched"
PIPELINE_STATUS_DRAFT_READY = "draft_ready"
PIPELINE_STATUS_REVIEWED = "reviewed"
PIPELINE_STATUS_APPLY_IN_PROGRESS = "apply_in_progress"
PIPELINE_STATUS_APPLIED = "applied"
PIPELINE_STATUS_FAILED = "failed"
PIPELINE_STATUS_SKIPPED = "skipped"

PIPELINE_STATUSES_FLOW = (
    PIPELINE_STATUS_NEW,
    PIPELINE_STATUS_ENRICHED,
    PIPELINE_STATUS_DRAFT_READY,
    PIPELINE_STATUS_REVIEWED,
    PIPELINE_STATUS_APPLY_IN_PROGRESS,
    PIPELINE_STATUS_APPLIED,
)
PIPELINE_STATUSES_TERMINAL = (
    PIPELINE_STATUS_FAILED,
    PIPELINE_STATUS_SKIPPED,
)
PIPELINE_STATUSES_ALL = PIPELINE_STATUSES_FLOW + PIPELINE_STATUSES_TERMINAL


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # Source identification
    source: Mapped[str] = mapped_column(String(32), nullable=False)  # ba, stepstone_email, ...
    external_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    # Core fields
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    company_city: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    company_site: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)

    location_text: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    country: Mapped[str] = mapped_column(String(8), nullable=False, default="DE")
    is_remote: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    distance_km: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Description & classification (for later)
    description_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    description_html: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    vacancy_full_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    vacancy_full_html: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enrichment_source: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    enrichment_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    enrichment_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enriched_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    availability_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    availability_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    availability_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enrichment_auto_fail_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enrichment_auto_first_failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    enrichment_auto_last_failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    enrichment_auto_disabled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    salary_text: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    source_meta_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    language_guess: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)  # de/en/None
    seniority_guess: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # junior/mid/senior/None
    employment_type_guess: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    tags_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON list
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Dates
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    relisted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Heuristic flags
    is_excluded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_recruiter_guess: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_zeitarbeit_guess: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_pav_guess: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_jobs_source_external_id"),
    )


class JobTombstone(Base):
    __tablename__ = "job_tombstones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    old_job_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(String(64), nullable=False, default="deleted")
    deleted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("fingerprint", name="uq_job_tombstones_fingerprint"),
        UniqueConstraint("source", "external_id", name="uq_job_tombstones_source_external_id"),
    )


class JobSource(Base):
    __tablename__ = "job_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobs.id"), nullable=False)

    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    first_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("job_id", "source", name="uq_job_sources_job_source"),
    )


class JobVariant(Base):
    __tablename__ = "job_variants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobs.id"), nullable=False)

    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    location_text: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    first_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint(
            "job_id",
            "source",
            "city",
            "url",
            name="uq_job_variants_identity",
        ),
    )


class JobContact(Base):
    __tablename__ = "job_contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobs.id"), nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)

    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    source: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)  # from_vacancy/user_entered
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_job_contacts_user_job"),
    )


class CompanyProfile(Base):
    __tablename__ = "company_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_key: Mapped[str] = mapped_column(String(255), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "canonical_key", name="uq_company_profiles_user_key"),
    )


class CompanyAlias(Base):
    __tablename__ = "company_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    profile_id: Mapped[int] = mapped_column(Integer, ForeignKey("company_profiles.id"), nullable=False)
    alias_name: Mapped[str] = mapped_column(String(255), nullable=False)
    alias_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "alias_key", name="uq_company_aliases_user_key"),
    )


class JobAction(Base):
    __tablename__ = "job_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobs.id"), nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)

    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    action_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Application(Base):
    """
    One row per job application (Jobcenter-friendly).
    job_id is UNIQUE: default is one application per job.
    """
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobs.id"), nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)

    bewerbungsdatum: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    unternehmen_name: Mapped[str] = mapped_column(String(255), nullable=False)
    unternehmen_city: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)

    # Jobcenter: Stellenbeschreibung == title
    stellenbeschreibung_title: Mapped[str] = mapped_column(String(255), nullable=False)

    # 1 persoenlich, 2 schriftlich, 3 online/portal, 4 e-mail
    art_der_bewerbung: Mapped[int] = mapped_column(Integer, nullable=False)

    # Ergebnis
    ergebnis: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    ergebnis_datum: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    # Contact snapshot
    ansprechpartner_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    ansprechpartner_kontakt: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Extras
    quelle: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    link: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    notiz: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    apply_override_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    apply_gate_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    apply_channel: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    apply_channel_detail: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    user_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Jobcenter reporting
    jobcenter_reported: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    jobcenter_reported_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    jobcenter_last_reported_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    jobcenter_last_reported_ergebnis: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_applications_user_job"),
    )


class ApplicationPipeline(Base):
    __tablename__ = "application_pipeline"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("jobs.id"),
        nullable=False,
    )
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=PIPELINE_STATUS_NEW,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    apply_channel: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    apply_channel_detail: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    user_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_application_pipeline_user_job"),
    )


class ApplicationDraft(Base):
    __tablename__ = "application_drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("jobs.id"),
        nullable=False,
    )
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)

    resume_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    letter_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    prev_resume_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    prev_letter_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    action_state_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    review_warnings_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    preflight_report_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    llm_review_raw_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    llm_review_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    llm_review_payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resume_diff_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resume_export_model_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    llm_review_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_applied_llm_review_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    last_generated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_application_drafts_user_job"),
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    jobcenter_aktenzeichen: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )


class UserJob(Base):
    __tablename__ = "user_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobs.id"), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    is_excluded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_user_jobs_user_job"),
    )


class UserSearchSettings(Base):
    __tablename__ = "user_search_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    city: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    radius_km: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    keywords: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    arbeitnow_city_targets_csv: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ba_it_100_enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ba_branche: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    gmail_label: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    gmail_query: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    gmail_max_messages: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    gmail_credentials_file: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    gmail_token_file: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enabled_sources_csv: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    __table_args__ = (
        UniqueConstraint("user_id", name="uq_user_search_settings_user_id"),
    )


class CandidateProfile(Base):
    __tablename__ = "candidate_profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    links_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    preferred_work_mode: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    jobcenter_aktenzeichen: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    profile_memory_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resume_builder_payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resume_builder_payload_backup_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resume_builder_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    resume_builder_source_doc_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    resume_builder_pending_import_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    __table_args__ = (
        UniqueConstraint("user_id", name="uq_candidate_profile_user_id"),
    )


class CandidateDocument(Base):
    __tablename__ = "candidate_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("candidate_profile.id"),
        nullable=False,
    )
    doc_type: Mapped[str] = mapped_column(String(64), nullable=False, default="other")
    original_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    stored_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    public_link: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class CandidateSkill(Base):
    __tablename__ = "candidate_skills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("candidate_profile.id"),
        nullable=False,
    )
    skill_name: Mapped[str] = mapped_column(String(128), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="have")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    __table_args__ = (
        UniqueConstraint("profile_id", "skill_name", name="uq_candidate_skills_profile_skill"),
    )


class CandidateProject(Base):
    __tablename__ = "candidate_projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("candidate_profile.id"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    stack_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    result_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    evidence_link: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )


class CandidateUnclearPhrase(Base):
    __tablename__ = "candidate_unclear_phrases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    phrase: Mapped[str] = mapped_column(String(255), nullable=False)
    context_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    decision_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    decision_value: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    decision_source: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    decision_author: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    decision_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    seen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "phrase", name="uq_candidate_unclear_user_phrase"),
    )

class Proof(Base):
    __tablename__ = "proofs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobs.id"), nullable=False)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    application_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("applications.id"), nullable=True)

    proof_type: Mapped[str] = mapped_column(String(32), nullable=False)  # gmail_sent, screenshot, ...
    proof_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class JobcenterReport(Base):
    __tablename__ = "jobcenter_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    rows_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    new_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    changed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    person_name_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    jobcenter_aktenzeichen_snapshot: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)


class JobcenterReportItem(Base):
    __tablename__ = "jobcenter_report_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(Integer, ForeignKey("jobcenter_reports.id"), nullable=False)
    application_id: Mapped[int] = mapped_column(Integer, ForeignKey("applications.id"), nullable=False)
    bewerbungsdatum_snapshot: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    unternehmen_name_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    unternehmen_city_snapshot: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    ansprechpartner_name_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    ansprechpartner_kontakt_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    stellenbeschreibung_title_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    art_der_bewerbung_snapshot: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    ergebnis_at_report: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    no_response_at_report: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_changed_snapshot: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    previous_ergebnis_snapshot: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class SourceRun(Base):
    __tablename__ = "source_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)

    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_success_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    cursor_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class SourceRunHistory(Base):
    __tablename__ = "source_run_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    ok: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    error_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    params_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class ProcessedMessage(Base):
    __tablename__ = "processed_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    gmail_message_id: Mapped[str] = mapped_column(String(255), nullable=False)
    gmail_thread_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    label: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    internal_unix: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    error_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    jobs_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    jobs_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    variants_upserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("user_id", "gmail_message_id", name="uq_processed_messages_user_msg"),
    )

class FilterProfile(Base):
    __tablename__ = "filter_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, default="default")

    exclude_terms_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    exclude_partial_terms_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    score_bonus_terms_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    score_penalty_terms_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", name="uq_filter_profiles_user_id"),
    )


class FilterProfileChange(Base):
    __tablename__ = "filter_profile_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(Integer, ForeignKey("filter_profiles.id"), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    actor: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
