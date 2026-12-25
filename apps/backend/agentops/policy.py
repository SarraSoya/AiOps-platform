from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from .workloads import workload_registry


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
    # None means the predicate was not observed. Unknown safety state fails closed.
    unhealthy: bool | None = None
    stateless: bool | None = None
    pdb_satisfied: bool | None = None
    namespace_opted_in: bool | None = None
    owner_uid_verified: bool | None = None
    chaos_active: bool | None = None
    maintenance_active: bool | None = None
    cooldown_active: bool | None = None
    action_budget_available: bool | None = None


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
    # No R2 capability is currently backed by an executor, verifier and
    # compensating operation. Unsupported advertised actions are forbidden.
    return Risk.R3


def authorize(action: Action, context: PolicyContext) -> Decision:
    risk = classify(action)
    try:
        remediable = {
            (item.namespace, item.name) for item in workload_registry().remediable()
        }
    except (OSError, ValueError):
        remediable = set()
    checks = {
        "target_namespace": any(namespace == action.namespace for namespace, _ in remediable),
        "target_allowlisted": (action.namespace, action.workload) in remediable,
        "unhealthy": context.unhealthy is True,
        "stateless": context.stateless is True,
        "pdb_satisfied": context.pdb_satisfied is True,
        "namespace_opted_in": context.namespace_opted_in is True,
        "owner_uid_verified": context.owner_uid_verified is True,
        "outside_chaos": context.chaos_active is False,
        "outside_maintenance": context.maintenance_active is False,
        "cooldown_clear": context.cooldown_active is False,
        "action_budget": context.action_budget_available is True,
    }
    if risk == Risk.R3:
        return Decision(risk, False, False, checks, "operation is forbidden")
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
