from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .db import connect
from .observability import normalize_alarm_event


def intake_event(event: dict[str, Any]) -> tuple[str, bool]:
    normalized = normalize_alarm_event(event)
    with connect() as connection:
        inserted = connection.execute(
            """
            INSERT INTO incident_events (event_id, fingerprint, payload)
            VALUES (%s, %s, %s::jsonb)
            ON CONFLICT (event_id) DO NOTHING
            RETURNING event_id
            """,
            (
                normalized["event_id"],
                normalized["fingerprint"],
                json.dumps(normalized["payload"]),
            ),
        ).fetchone()
        incident = connection.execute(
            """
            INSERT INTO incidents
                (fingerprint, state, severity, component, title, occurrence_count, last_event_at)
            VALUES (%s, 'DETECTED', %s, %s, %s, 1, %s)
            ON CONFLICT (fingerprint) DO UPDATE
            SET occurrence_count = incidents.occurrence_count + CASE WHEN %s THEN 1 ELSE 0 END,
                last_event_at = GREATEST(incidents.last_event_at, EXCLUDED.last_event_at),
                updated_at = now()
            RETURNING id
            """,
            (
                normalized["fingerprint"],
                normalized["severity"],
                normalized["component"],
                normalized["alarm_name"],
                normalized["observed_at"],
                inserted is not None,
            ),
        ).fetchone()
        assert incident is not None
        if inserted is not None:
            connection.execute(
                """
                INSERT INTO incident_evidence
                    (incident_id, source, template_version, payload, result_hash)
                VALUES (%s, 'eventbridge', 'alarm-v1', %s::jsonb,
                        encode(digest(convert_to(%s, 'UTF8'), 'sha256'), 'hex'))
                """,
                (incident["id"], json.dumps(normalized), json.dumps(normalized)),
            )
            connection.execute(
                """
                INSERT INTO orchestration_jobs (incident_id, status, next_attempt_at)
                VALUES (%s, 'pending', now())
                ON CONFLICT (incident_id) DO NOTHING
                """,
                (incident["id"],),
            )
        return str(incident["id"]), inserted is not None


def intake_fault_observation(
    experiment_id: str,
    manifest: dict[str, Any],
    *,
    observation: str,
    unhealthy: bool = False,
) -> str:
    """Create evidence only after an injected fault is actually observed."""
    event = {
        "id": f"chaos-observed-{experiment_id}",
        "time": datetime.now(timezone.utc).isoformat(),
        "detail": {
            "alarmName": f"agentops-observed-{manifest['fault'].replace('_', '-')}",
            "component": manifest["target"],
            "state": {"value": "ALARM"},
        },
    }
    incident_id, created = intake_event(event)
    if created:
        payload = {
            "direct": True,
            "supports": True,
            "unhealthy": unhealthy,
            "cause": observation,
            "experiment_id": experiment_id,
            "signal": manifest["fault"],
            "target": manifest["target"],
        }
        encoded = json.dumps(payload, sort_keys=True)
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO incident_evidence
                    (incident_id, source, template_version, payload, result_hash)
                VALUES (%s, 'chaos-observer', 'observed-fault-v1', %s::jsonb,
                        encode(digest(convert_to(%s, 'UTF8'), 'sha256'), 'hex'))
                """,
                (incident_id, encoded, encoded),
            )
            connection.execute(
                "UPDATE chaos_experiments SET incident_id=%s, updated_at=now() WHERE id=%s",
                (incident_id, experiment_id),
            )
    return incident_id
