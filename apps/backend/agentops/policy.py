from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


class Risk(StrEnum):
    R0 = "R0"
    R1 = "R1"
    R2 = "R2"
    R3 = "R3"


@dataclass(frozen=True)
class Action:
    action_type: str
    namespace: str
    workload: str
    parameters: dict[str, Any]

    @property
    def action_hash(self) -> str:
        payload = {
            "action_type": self.action_type,
            "namespace": self.namespace,
            "workload": self.workload,
            "parameters": self.parameters,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class PolicyContext:
    unhealthy: bool
    stateless: bool
    pdb_satisfied: bool
    chaos_active: bool = False
    maintenance_active: bool = False
    cooldown_active: bool = False
    action_budget_available: bool = True


@dataclass(frozen=True)
class Decision:
    risk: Risk
    allowed: bool
    requires_approval: bool
    checks: dict[str, bool]
    reason: str


def classify(action: Action) -> Risk:
    if action.action_type.startswith("read_"):
        return Risk.R0
    if action.action_type == "recreate_pod":
        return Risk.R1
    if action.action_type in {
        "rollback_deployment",
        "scale_workload",
        "pause_worker",
        "requeue_ingestion",
        "quarantine_document",
        "change_rag_configuration",
    }:
        return Risk.R2
    return Risk.R3


def authorize(action: Action, context: PolicyContext) -> Decision:
    risk = classify(action)
    checks = {
        "target_namespace": action.namespace == "target-app",
        "target_allowlisted": action.workload in {"rag-api", "rag-web", "ingestion-worker"},
        "unhealthy": context.unhealthy,
        "stateless": context.stateless,
        "pdb_satisfied": context.pdb_satisfied,
        "outside_chaos": not context.chaos_active,
        "outside_maintenance": not context.maintenance_active,
        "cooldown_clear": not context.cooldown_active,
        "action_budget": context.action_budget_available,
    }
    if risk == Risk.R3:
        return Decision(risk, False, False, checks, "operation is forbidden")
    if risk == Risk.R2:
        allowed = checks["target_namespace"] and checks["target_allowlisted"]
        return Decision(risk, allowed, True, checks, "exact unexpired human approval required")
    if risk == Risk.R0:
        return Decision(risk, checks["target_namespace"], False, checks, "read-only")
    allowed = action.action_type == "recreate_pod" and all(checks.values())
    return Decision(risk, allowed, False, checks, "bounded R1 policy" if allowed else "R1 precondition failed")


def approval_is_valid(approval: dict[str, Any], action: Action, now: datetime | None = None) -> bool:
    current = now or datetime.now(timezone.utc)
    try:
        expires = datetime.fromisoformat(str(approval["expires_at"]))
        return bool(approval["approved"]) and approval["action_hash"] == action.action_hash and expires > current
    except (KeyError, TypeError, ValueError):
        return False
