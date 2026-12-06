"""Metadata-only physical episode manifests; raw media is never accepted here."""

from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, Field, StringConstraints, model_validator
from sqlalchemy import Column, String, Table, UniqueConstraint, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError

from .. import db
from ..schemas import Contract

router = APIRouter(prefix="/episodes", tags=["episodes"])
MetadataRef = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=300,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.@-]*$",
    ),
]

registry = Table(
    "episode_manifest_registry",
    db.meta,
    Column("episode_key", String(64), primary_key=True),
    Column("site", String(120), nullable=False),
    Column("episode_id", String(300), nullable=False),
    Column("source_episode_sha256", String(64), nullable=False),
    Column("manifest_sha256", String(64), nullable=False),
    Column("artifact_id", String(96), nullable=False),
    UniqueConstraint("site", "episode_id", name="uq_episode_manifest_site_id"),
    UniqueConstraint("site", "source_episode_sha256", name="uq_episode_manifest_site_source"),
)


class EpisodeManifest(Contract):
    site: str = Field(min_length=1, max_length=120)
    task_family: str = Field(min_length=1, max_length=120)
    episode_id: MetadataRef
    source_episode_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    physical_run_ref: MetadataRef
    policy_revision: str = Field(min_length=1, max_length=180)
    setup_id: str = Field(min_length=1, max_length=180)
    sampling_frame_ref: MetadataRef
    recorded_at: AwareDatetime
    consent_record_ref: MetadataRef
    privacy_review_ref: MetadataRef
    retention_policy_ref: MetadataRef
    study_ref: MetadataRef | None = None
    trial_ref: MetadataRef | None = None
    source_verification_receipt_ref: MetadataRef | None = None
    source_verification_receipt_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_verification_claimed_source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def receipt_link_is_complete_and_matches_source(self):
        if (self.study_ref is None) != (self.trial_ref is None):
            raise ValueError("Study and trial references must be supplied together")
        receipt_values = (
            self.source_verification_receipt_ref,
            self.source_verification_receipt_sha256,
            self.source_verification_claimed_source_sha256,
        )
        if any(value is not None for value in receipt_values) and not all(
            value is not None for value in receipt_values
        ):
            raise ValueError("Source verification receipt reference and both hashes must be supplied together")
        if (
            self.source_verification_claimed_source_sha256 is not None
            and self.source_verification_claimed_source_sha256 != self.source_episode_sha256
        ):
            raise ValueError("Receipt's claimed source hash must match source_episode_sha256")
        return self


def manifest_binding(
    conn,
    *,
    manifest_id: str | None,
    physical_run_ref: str,
    site: str | None,
    task_family: str | None,
    policy_revision: str | None,
    setup_id: str | None = None,
    study_ref: str | None = None,
    trial_ref: str | None = None,
) -> dict:
    """Match an observation to a registered manifest without upgrading its evidence status."""
    required = os.getenv("WORLDOS_ENVIRONMENT", "development").strip().lower() == "production"
    if not manifest_id:
        if required:
            raise HTTPException(422, "Production physical observations require an episode manifest")
        return {
            "episode_manifest_id": None,
            "episode_manifest_binding_status": "UNLINKED_RUN_REFERENCE_ONLY",
            "field_validation_status": "NOT_ESTABLISHED",
        }
    if not site or not task_family or not policy_revision:
        raise HTTPException(422, "Manifest-linked observations require frozen site, task, and policy revision")
    manifest = db.get(conn, manifest_id, "episode_manifest")
    inputs = conn.scalar(
        select(db.records.c.inputs).where(
            db.records.c.id == manifest_id,
            db.records.c.kind == "episode_manifest",
        )
    ) or {}
    output_fields = {
        "manifest_sha256", "source_hash_status", "consent_status", "privacy_review_status",
        "retention_status", "stored_scope", "raw_media_accepted",
        "retention_enforced_by_worldos", "field_validation_status",
        "source_episode_sha256", "source_verification_receipt_ref",
        "source_verification_receipt_sha256", "source_verification_claimed_source_sha256",
        "source_verification_receipt_link_status", "source_verification_receipt_content_status",
        "study_ref", "trial_ref", "site", "task_family", "episode_id", "physical_run_ref",
        "policy_revision", "setup_id", "sampling_frame_ref", "recorded_at",
    }
    outputs = {key: manifest[key] for key in output_fields if key in manifest}
    artifact_sha = db.digest({"kind": "episode_manifest", "inputs": inputs, "outputs": outputs})
    if (
        db.digest(inputs) != manifest.get("manifest_sha256")
        or artifact_sha != manifest.get("sha256")
        or manifest_id != "episode_manifest_" + artifact_sha
    ):
        raise HTTPException(409, "Episode manifest integrity verification failed")
    expected = {
        "site": site,
        "task_family": task_family,
        "physical_run_ref": physical_run_ref,
        "policy_revision": policy_revision,
    }
    if setup_id is not None:
        expected["setup_id"] = setup_id
    if study_ref is not None:
        expected["study_ref"] = study_ref
    if trial_ref is not None:
        expected["trial_ref"] = trial_ref
    mismatches = [key for key, value in expected.items() if inputs.get(key) != value]
    if mismatches:
        raise HTTPException(422, "Episode manifest does not match observation fields: " + ", ".join(mismatches))
    return {
        "episode_manifest_id": manifest_id,
        "episode_manifest_sha256": manifest.get("manifest_sha256"),
        "source_episode_sha256": inputs.get("source_episode_sha256"),
        "study_ref": inputs.get("study_ref"),
        "trial_ref": inputs.get("trial_ref"),
        "source_hash_status": manifest.get("source_hash_status"),
        "source_verification_receipt_ref": inputs.get("source_verification_receipt_ref"),
        "source_verification_receipt_sha256": inputs.get("source_verification_receipt_sha256"),
        "source_verification_claimed_source_sha256": inputs.get("source_verification_claimed_source_sha256"),
        "source_verification_receipt_link_status": manifest.get("source_verification_receipt_link_status"),
        "source_verification_receipt_content_status": manifest.get("source_verification_receipt_content_status"),
        "consent_status": manifest.get("consent_status"),
        "privacy_review_status": manifest.get("privacy_review_status"),
        "retention_status": manifest.get("retention_status"),
        "episode_manifest_binding_status": "REFERENCE_MATCHED_SOURCE_UNVERIFIED",
        "field_validation_status": "NOT_ESTABLISHED_BY_MANIFEST",
    }


@router.post("")
def register_episode(req: EpisodeManifest) -> dict:
    """Store lineage and governance metadata without accepting media or validating claims."""
    inputs = req.model_dump(mode="json")
    manifest_sha = db.digest(inputs)
    episode_key = db.digest([req.site, req.episode_id])
    try:
        with db.engine.begin() as conn:
            existing = conn.execute(
                select(registry.c.manifest_sha256, registry.c.artifact_id).where(
                    registry.c.episode_key == episode_key
                )
            ).mappings().one_or_none()
            if existing:
                if existing["manifest_sha256"] != manifest_sha:
                    raise HTTPException(409, "This site and episode ID already have a different manifest")
                return db.get(conn, existing["artifact_id"], "episode_manifest")

            receipt = db.save(conn, "episode_manifest", "episode_manifest_id", inputs, {
                "manifest_sha256": manifest_sha,
                "source_episode_sha256": req.source_episode_sha256,
                "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED",
                "study_ref": req.study_ref,
                "trial_ref": req.trial_ref,
                "site": req.site,
                "task_family": req.task_family,
                "episode_id": req.episode_id,
                "physical_run_ref": req.physical_run_ref,
                "policy_revision": req.policy_revision,
                "setup_id": req.setup_id,
                "sampling_frame_ref": req.sampling_frame_ref,
                "recorded_at": req.recorded_at.isoformat(),
                "source_verification_receipt_ref": req.source_verification_receipt_ref,
                "source_verification_receipt_sha256": req.source_verification_receipt_sha256,
                "source_verification_claimed_source_sha256": req.source_verification_claimed_source_sha256,
                "source_verification_receipt_link_status": (
                    "REFERENCE_RECORDED_UNVERIFIED"
                    if req.source_verification_receipt_ref is not None
                    else "NOT_PROVIDED"
                ),
                "source_verification_receipt_content_status": "NOT_FETCHED",
                "consent_status": "OPERATOR_REPORTED_UNVERIFIED",
                "privacy_review_status": "OPERATOR_REPORTED_UNVERIFIED",
                "retention_status": "OPERATOR_REPORTED_UNVERIFIED",
                "stored_scope": "Metadata only; raw media and media locations are not accepted.",
                "raw_media_accepted": False,
                "retention_enforced_by_worldos": False,
                "field_validation_status": "NOT_ESTABLISHED_BY_MANIFEST",
            })
            dialect = sqlite if conn.dialect.name == "sqlite" else postgresql
            inserted = conn.execute(
                dialect.insert(registry).values(
                    episode_key=episode_key,
                    site=req.site,
                    episode_id=req.episode_id,
                    source_episode_sha256=req.source_episode_sha256,
                    manifest_sha256=manifest_sha,
                    artifact_id=receipt["episode_manifest_id"],
                ).on_conflict_do_nothing(index_elements=["episode_key"])
            )
            if inserted.rowcount != 1:
                current = conn.execute(
                    select(registry.c.manifest_sha256, registry.c.artifact_id).where(
                        registry.c.episode_key == episode_key
                    )
                ).mappings().one()
                if current["manifest_sha256"] != manifest_sha:
                    raise HTTPException(409, "This site and episode ID already have a different manifest")
                return db.get(conn, current["artifact_id"], "episode_manifest")
            return receipt
    except IntegrityError as exc:
        raise HTTPException(409, "This site and source episode hash already have a manifest") from exc
