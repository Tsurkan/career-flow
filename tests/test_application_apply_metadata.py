from app.models import Job
from app.services.application_apply_metadata import (
    APPLY_CHANNEL_COMPANY_SITE,
    APPLY_CHANNEL_EMAIL,
    APPLY_CHANNEL_GMAIL_DRAFT,
    APPLY_CHANNEL_MANUAL_OTHER,
    APPLY_CHANNEL_SOURCE_PORTAL,
    merge_apply_metadata,
    suggest_apply_metadata,
)


def test_apply_metadata_suggests_known_source_portal():
    job = Job(source="ba", url="https://www.arbeitsagentur.de/jobsuche/jobdetail/123")

    metadata = suggest_apply_metadata(job)

    assert metadata.apply_channel == APPLY_CHANNEL_SOURCE_PORTAL
    assert metadata.apply_channel_detail == "ba"


def test_apply_metadata_suggests_email_for_email_source():
    job = Job(source="indeed_email", url="https://example.org/vacancy")

    metadata = suggest_apply_metadata(job)

    assert metadata.apply_channel == APPLY_CHANNEL_EMAIL
    assert metadata.apply_channel_detail == "indeed_email"


def test_apply_metadata_suggests_company_site_for_career_url():
    job = Job(source="user_added", url="https://company.example/careers/backend")

    metadata = suggest_apply_metadata(job)

    assert metadata.apply_channel == APPLY_CHANNEL_COMPANY_SITE
    assert metadata.apply_channel_detail == "company.example"


def test_apply_metadata_supports_gmail_preparation():
    metadata = suggest_apply_metadata(Job(source="ba"), prepared_gmail=True)

    assert metadata.apply_channel == APPLY_CHANNEL_GMAIL_DRAFT
    assert metadata.apply_channel_detail == "gmail"


def test_apply_metadata_keeps_manual_override_and_compacts_note():
    job = Job(source="")

    metadata = merge_apply_metadata(
        job=job,
        apply_channel="manual_other",
        apply_channel_detail="  Phone screen  ",
        user_note="  remember   salary range  ",
    )

    assert metadata.apply_channel == APPLY_CHANNEL_MANUAL_OTHER
    assert metadata.apply_channel_detail == "Phone screen"
    assert metadata.user_note == "remember salary range"
