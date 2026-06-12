from __future__ import annotations

import re
import unicodedata

from app.i18n import T
from app.models import Job
from app.services.profile_evidence import normalize_doc_type


_REQUIRED_CUES = (
    "required",
    "must",
    "mandatory",
    "please attach",
    "please provide",
    "submit",
    "erforderlich",
    "zwingend",
    "bitte",
    "einreichen",
    "unterlagen",
    "nachweise",
)


def _doc_label(doc_type: str) -> str:
    return T[f"profile.doc_type.{doc_type}"]


_DOCUMENT_ALIASES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("cv", ("lebenslauf", "resume", "curriculum vitae", "cv"), _doc_label("cv")),
    (
        "cover_letter",
        ("anschreiben", "cover letter", "motivationsschreiben", "bewerbungsschreiben", "motivation letter"),
        _doc_label("cover_letter"),
    ),
    ("zeugnis", ("zeugnis", "zeugnisse", "arbeitszeugnis", "arbeitszeugnisse", "reference", "references"), _doc_label("zeugnis_plural")),
    (
        "diploma_translation",
        ("diploma translation", "degree translation", "translated diploma", "translated degree", "translation of diploma"),
        _doc_label("diploma_translation"),
    ),
    ("diploma", ("diploma", "degree", "abschluss", "abschlusszeugnis", "diplom", "urkunde"), _doc_label("diploma_extended")),
    ("anerkennung_zab", ("zab", "anerkennung", "berufsanerkennung", "recognition", "anabin"), _doc_label("anerkennung_zab")),
    ("certificate", ("certificate", "certificates", "certification", "zertifikat", "zertifikate"), _doc_label("certificate_plural")),
)

_CANONICAL_LABELS = {doc_type: label for doc_type, _tokens, label in _DOCUMENT_ALIASES}


def canonical_document_label(doc_type: str, *, label_hint: str = "") -> str:
    clean_doc_type = normalize_doc_type(doc_type)
    return _CANONICAL_LABELS.get(clean_doc_type, str(label_hint or "").strip())


def resolve_document_requirement(value: str | None, *, subject_key: str = "") -> tuple[str, str]:
    candidates = [str(subject_key or "").strip(), str(value or "").strip()]
    for raw in candidates:
        clean = str(raw or "").strip()
        if not clean:
            continue
        direct_doc_type = normalize_doc_type(clean)
        direct_label = canonical_document_label(direct_doc_type, label_hint=clean)
        if direct_doc_type != "other" or clean.lower() == "other":
            return direct_doc_type, direct_label

        folded = unicodedata.normalize("NFKD", clean).encode("ascii", "ignore").decode("ascii").lower()
        folded = re.sub(r"[^a-z0-9]+", " ", folded).strip()
        for doc_type, tokens, label in _DOCUMENT_ALIASES:
            if any(token in folded for token in tokens):
                return doc_type, label
    return normalize_doc_type(value), str(value or "").strip()


def _vacancy_segments(job: Job | None) -> list[str]:
    if not job:
        return []
    text = "\n".join(
        [
            (job.title or "").strip(),
            (job.vacancy_full_text or "").strip(),
            (job.description_text or "").strip(),
        ]
    )
    chunks = re.split(r"[\n\r.;\u2022]+", text)
    out: list[str] = []
    for raw in chunks:
        clean = re.sub(r"\s+", " ", (raw or "").strip().lower())
        if clean:
            out.append(clean)
    return out


def _is_required_segment(segment: str) -> bool:
    return any(cue in segment for cue in _REQUIRED_CUES)


def _merge_requirement(doc_type: str, *, is_required: bool, minimum: set[str], required_extended: set[str], recommended: set[str]) -> None:
    clean_doc_type = normalize_doc_type(doc_type)
    if not clean_doc_type:
        return
    if clean_doc_type == "cv":
        minimum.add("cv")
        return
    if clean_doc_type == "cover_letter":
        if is_required:
            minimum.add("cover_letter")
        else:
            recommended.add("cover_letter")
        return
    if is_required:
        required_extended.add(clean_doc_type)
        recommended.discard(clean_doc_type)
        return
    if clean_doc_type not in minimum and clean_doc_type not in required_extended:
        recommended.add(clean_doc_type)


def required_doc_types_for_job(job: Job | None, *, normalized_payload: dict | None = None) -> tuple[list[str], list[str], list[str]]:
    minimum: set[str] = {"cv"}
    required_extended: set[str] = set()
    recommended: set[str] = set()

    if isinstance(normalized_payload, dict):
        for row in normalized_payload.get("documents_items") or []:
            if not isinstance(row, dict):
                continue
            doc_type, _label = resolve_document_requirement(
                row.get("short_label"),
                subject_key=str(row.get("subject_key") or ""),
            )
            if not doc_type:
                continue
            _merge_requirement(
                doc_type,
                is_required=bool(row.get("required")),
                minimum=minimum,
                required_extended=required_extended,
                recommended=recommended,
            )

    for segment in _vacancy_segments(job):
        for doc_type, tokens, _label in _DOCUMENT_ALIASES:
            if not any(token in segment for token in tokens):
                continue
            _merge_requirement(
                doc_type,
                is_required=_is_required_segment(segment),
                minimum=minimum,
                required_extended=required_extended,
                recommended=recommended,
            )

    minimum_out = sorted(minimum)
    required_out = sorted(required_extended - minimum)
    recommended_out = sorted(recommended - set(minimum_out) - set(required_out))
    return minimum_out, required_out, recommended_out
