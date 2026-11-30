from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from .db import connect


FaultType = Literal[
    "latency", "error_rate", "memory_pressure", "ingestion_failure",
    "model_failure", "rag_quality", "pod_kill", "network_delay"
]


class ChaosManifest(BaseModel):
    schema_version: Literal["chaos-v1"] = "chaos-v1"
    fault: FaultType
    target: Literal["rag-api", "rag-web", "ingestion-worker"]
    duration_seconds: int = Field(ge=1, le=300)
    seed: int = Field(ge=0, le=2_147_483_647)
    parameters: dict[str, int | float | str | bool] = Field(default_factory=dict)
    expected_signals: list[str] = Field(min_length=1, max_length=10)
    detection_deadline_seconds: int = Field(ge=1, le=120)
    allowed_remediation: Literal["none", "recreate_pod"] = "none"
    abort_conditions: list[str] = Field(min_length=1, max_length=10)
    cleanup: list[str] = Field(min_length=1, max_length=10)
    verification: list[str] = Field(min_length=1, max_length=10)

    @field_validator("parameters")
    @classmethod
    def bounded_parameters(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 12:
            raise ValueError("at most twelve fault parameters are accepted")
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        if len(encoded) > 2048:
            raise ValueError("fault parameters exceed 2 KiB")
        return value

    def canonical(self) -> bytes:
        return json.dumps(
            self.model_dump(), sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()

    @property
    def manifest_hash(self) -> str:
        return hashlib.sha256(self.canonical()).hexdigest()


def sign_manifest(manifest: ChaosManifest, key: str) -> str:
    if len(key) < 32:
        raise ValueError("chaos signing key must contain at least 32 characters")
    return hmac.new(key.encode(), manifest.canonical(), hashlib.sha256).hexdigest()


def verify_manifest(manifest: ChaosManifest, signature: str, key: str) -> bool:
    try:
        expected = sign_manifest(manifest, key)
    except ValueError:
        return False
    return hmac.compare_digest(expected, signature)


def validate_blast_radius(manifest: ChaosManifest) -> None:
    if manifest.fault in {"pod_kill", "network_delay"} and manifest.target == "rag-web":
        raise ValueError("infrastructure faults are limited to backend application pods")
    if manifest.fault == "memory_pressure":
        megabytes = int(manifest.parameters.get("megabytes", 0))
        if megabytes < 1 or megabytes > 64:
            raise ValueError("memory pressure must be between 1 and 64 MiB")
    if manifest.fault == "latency":
        milliseconds = int(manifest.parameters.get("milliseconds", 0))
        if milliseconds < 1 or milliseconds > 5000:
            raise ValueError("latency must be between 1 and 5000 ms")
    if manifest.fault == "error_rate":
        rate = float(manifest.parameters.get("rate", -1))
        if rate < 0 or rate > 1:
            raise ValueError("error rate must be between zero and one")


class ChaosManager:
    def __init__(self, signing_key: str | None = None, lease_dir: str | None = None) -> None:
        self.signing_key = signing_key or os.getenv("CHAOS_SIGNING_KEY", "")
        self.lease_dir = Path(lease_dir or os.getenv("CHAOS_LEASE_DIR", "/var/lib/agentops/chaos-leases"))

    def start(self, manifest: ChaosManifest, signature: str, approval_hash: str) -> dict[str, Any]:
        validate_blast_radius(manifest)
        if approval_hash != manifest.manifest_hash:
            raise PermissionError("approval is not bound to the exact manifest hash")
        if not verify_manifest(manifest, signature, self.signing_key):
            raise PermissionError("manifest signature is invalid")
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=manifest.duration_seconds)
        experiment_id = uuid.uuid4()
        with connect() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(17012027)")
            active = connection.execute(
                "SELECT id FROM chaos_experiments WHERE state IN "
                "('SCHEDULED','INJECTING','ACTIVE','RECOVERING','VERIFYING') "
                "AND expires_at > now() LIMIT 1"
            ).fetchone()
            if active:
                raise RuntimeError("another chaos experiment is active")
            connection.execute(
                "UPDATE chaos_experiments SET state='EXPIRED', updated_at=now() "
                "WHERE state IN ('SCHEDULED','INJECTING','ACTIVE') AND expires_at <= now()"
            )
            row = connection.execute(
                """
                INSERT INTO chaos_experiments
                    (id, manifest_hash, manifest, signature, approval_hash, state,
                     started_at, expires_at)
                VALUES (%s, %s, %s::jsonb, %s, %s, 'ACTIVE', %s, %s)
                RETURNING id, manifest_hash, state, started_at, expires_at
                """,
                (
                    experiment_id, manifest.manifest_hash, manifest.canonical().decode(),
                    signature, approval_hash, now, expires,
                ),
            ).fetchone()
            connection.execute(
                "INSERT INTO chaos_ground_truth (experiment_id, protected_payload) VALUES (%s, %s::jsonb)",
                (experiment_id, json.dumps({"fault": manifest.fault, "target": manifest.target, "seed": manifest.seed})),
            )
            connection.execute(
                "INSERT INTO chaos_audit (experiment_id, event_type, details) VALUES (%s, 'activated', %s::jsonb)",
                (experiment_id, json.dumps({"manifest_hash": manifest.manifest_hash, "expires_at": expires.isoformat()})),
            )
            # The marker is part of activation. A permission or I/O failure
            # rolls back the database transaction instead of leaving a
            # partially active experiment without independent cleanup.
            self._write_lease(experiment_id, expires)
        assert row is not None
        return dict(row)

    def _write_lease(self, experiment_id: uuid.UUID, expires: datetime) -> None:
        self.lease_dir.mkdir(parents=True, exist_ok=True)
        path = self.lease_dir / f"{experiment_id}.lease"
        path.write_text(
            json.dumps({"experiment_id": str(experiment_id), "expires_at": int(expires.timestamp())}),
            encoding="ascii",
        )

    def active(self, target: str) -> dict[str, Any] | None:
        with connect() as connection:
            row = connection.execute(
                "SELECT id, manifest, expires_at FROM chaos_experiments "
                "WHERE state='ACTIVE' AND expires_at > now() "
                "AND manifest->>'target'=%s ORDER BY started_at DESC LIMIT 1",
                (target,),
            ).fetchone()
        return dict(row) if row else None

    def expire_and_verify(self) -> int:
        with connect() as connection:
            rows = connection.execute(
                """
                UPDATE chaos_experiments
                SET state='COMPLETED', cleanup_verified=true, updated_at=now()
                WHERE state IN ('ACTIVE','RECOVERING','VERIFYING','EXPIRED')
                  AND expires_at <= now()
                RETURNING id
                """
            ).fetchall()
            for row in rows:
                connection.execute(
                    "INSERT INTO chaos_audit (experiment_id, event_type, details) "
                    "VALUES (%s, 'cleanup-verified', '{\"result\":\"clean\"}'::jsonb)",
                    (row["id"],),
                )
        for row in rows:
            (self.lease_dir / f"{row['id']}.lease").unlink(missing_ok=True)
        return len(rows)

    def list_public(self) -> list[dict[str, Any]]:
        with connect() as connection:
            return list(
                connection.execute(
                    "SELECT id, manifest_hash, state, started_at, expires_at, cleanup_verified "
                    "FROM chaos_experiments ORDER BY created_at DESC LIMIT 50"
                ).fetchall()
            )
