from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .db import connect
from .observability import normalize_alarm_event, normalize_signal_events
from .instrumentation import INCIDENT_DELIVERY_LAG


def _store_normalized(normalized: dict[str, Any]) -> tuple[str | None, bool]:
    """Persist one delivery and correlate it to a time-bounded incident episode."""
    observed = datetime.fromisoformat(str(normalized["observed_at"]))
    INCIDENT_DELIVERY_LAG.labels(normalized["source"]).observe(
        max(0.0, (datetime.now(timezone.utc) - observed).total_seconds())
    )
    with connect() as connection:
        inserted = connection.execute(
            """
            INSERT INTO incident_events
                (event_id, fingerprint, source, signal_state, observed_at, payload)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (event_id) DO NOTHING
            RETURNING event_id
            """,
            (
                normalized["event_id"], normalized["fingerprint"], normalized["source"],
                normalized["state"], normalized["observed_at"], json.dumps(normalized["payload"]),
            ),
        ).fetchone()
        if inserted is None:
            prior = connection.execute(
                "SELECT incident_id FROM incident_events WHERE event_id=%s",
                (normalized["event_id"],),
            ).fetchone()
            return (str(prior["incident_id"]) if prior and prior["incident_id"] else None), False

        if normalized["state"] == "RESOLVED":
            incident = connection.execute(
                """
                UPDATE incidents
                SET state='RESOLVED', episode_closed_at=%s,
                    last_event_at=GREATEST(last_event_at, %s), updated_at=now()
                WHERE id=(
                    SELECT id FROM incidents
                    WHERE fingerprint=%s AND episode_closed_at IS NULL
                      AND episode_started_at <= %s
                    ORDER BY episode_started_at DESC
                    FOR UPDATE SKIP LOCKED LIMIT 1
                )
                RETURNING id
                """,
                (
                    normalized["observed_at"], normalized["observed_at"],
                    normalized["fingerprint"], normalized["observed_at"],
                ),
            ).fetchone()
            if incident:
                connection.execute(
                    "UPDATE orchestration_jobs SET status='completed', lease_owner=NULL, "
                    "lease_token=NULL, lease_expires_at=NULL, updated_at=now() "
                    "WHERE incident_id=%s AND status IN ('pending','retry','awaiting_approval')",
                    (incident["id"],),
                )
                connection.execute(
                    "UPDATE incident_events SET incident_id=%s WHERE event_id=%s",
                    (incident["id"], normalized["event_id"]),
                )
                return str(incident["id"]), True
            return None, True

        # Do not open a new episode for an active delivery that predates a known recovery.
        prior_episode = connection.execute(
            """
            SELECT id FROM incidents
            WHERE fingerprint=%s AND episode_closed_at IS NOT NULL
              AND episode_started_at <= %s AND episode_closed_at >= %s
            ORDER BY episode_started_at DESC LIMIT 1
            """,
            (normalized["fingerprint"], normalized["observed_at"], normalized["observed_at"]),
        ).fetchone()
        if prior_episode:
            connection.execute(
                "UPDATE incident_events SET incident_id=%s WHERE event_id=%s",
                (prior_episode["id"], normalized["event_id"]),
            )
            return str(prior_episode["id"]), True

        incident = connection.execute(
            """
            INSERT INTO incidents
                (fingerprint, state, severity, component, title, occurrence_count,
                 last_event_at, source, resource_identity, episode_started_at)
            VALUES (%s, 'DETECTED', %s, %s, %s, 1, %s, %s, %s::jsonb, %s)
            ON CONFLICT (fingerprint) WHERE episode_closed_at IS NULL DO UPDATE
            SET occurrence_count=incidents.occurrence_count + 1,
                severity=EXCLUDED.severity,
                last_event_at=GREATEST(incidents.last_event_at, EXCLUDED.last_event_at),
                updated_at=now()
            RETURNING id
            """,
            (
                normalized["fingerprint"], normalized["severity"], normalized["component"],
                normalized["signal_name"], normalized["observed_at"], normalized["source"],
                json.dumps(normalized["resource_identity"]), normalized["observed_at"],
            ),
        ).fetchone()
        assert incident is not None
        connection.execute(
            "UPDATE incident_events SET incident_id=%s WHERE event_id=%s",
            (incident["id"], normalized["event_id"]),
        )
        encoded = json.dumps(normalized, sort_keys=True)
        connection.execute(
            """
            INSERT INTO incident_evidence
                (incident_id, source, template_version, payload, result_hash)
            VALUES (%s, %s, 'signal-v2', %s::jsonb,
                    encode(digest(convert_to(%s, 'UTF8'), 'sha256'), 'hex'))
            """,
            (incident["id"], normalized["source"], encoded, encoded),
        )
        connection.execute(
            """
            INSERT INTO orchestration_jobs (incident_id, status, next_attempt_at)
            VALUES (%s, 'pending', now())
            ON CONFLICT (incident_id) DO NOTHING
            """,
            (incident["id"],),
        )
        return str(incident["id"]), True


def intake_event(event: dict[str, Any]) -> tuple[str | None, bool]:
    return _store_normalized(normalize_alarm_event(event))


def intake_events(event: dict[str, Any]) -> list[tuple[str | None, bool]]:
    """Normalize a possibly batched Alertmanager envelope atomically per signal."""
    return [_store_normalized(item) for item in normalize_signal_events(event)]


def intake_fault_observation(
    experiment_id: str,
    manifest: dict[str, Any],
    *,
    observation: str,
    unhealthy: bool = False,
) -> str:
    """Record only an observed symptom; fault truth stays in the assessor store.

    ``observation`` and ``unhealthy`` remain accepted for compatibility with chaos
    controllers, but are deliberately excluded from investigation evidence.
    """
    del observation, unhealthy
    event = {
        "id": f"symptom-observed-{experiment_id}",
        "source": "aws.cloudwatch",
        "detail-type": "CloudWatch Alarm State Change",
        "time": datetime.now(timezone.utc).isoformat(),
        "detail": {
            "alarmName": f"agentops-{manifest['target']}-symptom",
            "component": manifest["target"],
            "severity": "warning",
            "state": {"value": "ALARM"},
        },
    }
    incident_id, _ = intake_event(event)
    if incident_id is None:
        raise RuntimeError("observed symptom did not correlate to an active incident")
    with connect() as connection:
        # This link is assessor/control-plane metadata and is never copied into RCA evidence.
        connection.execute(
            "UPDATE chaos_experiments SET incident_id=%s, updated_at=now() WHERE id=%s",
            (incident_id, experiment_id),
        )
    return incident_id
