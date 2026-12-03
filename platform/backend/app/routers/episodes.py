"""Metadata-only physical episode manifests; raw media is never accepted here."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, Field, StringConstraints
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
                "source_hash_status": "OPERATOR_SUPPLIED_UNVERIFIED",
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
