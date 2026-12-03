"""Core domain types for the license-plate review and workshop simulation.

The plate machine is a pure cross-product matcher: a plate engraves a set of
service markers on its left and a set of ``(zone, action)`` combinations on
its right.  A concrete request ``(service, zone, action)`` is released by a
plate exactly when the service marker is engraved on that same plate and the
zone/action combination is engraved on its right.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from grantmap.inventory import Permission

# A right-side engraving is the same literal pair as a catalog permission:
# ``scope`` is the cabinet zone (柜区) and ``operation`` is the action (动作).
Combo = Permission


def combo(zone: str, action: str) -> Combo:
    """Build one engraved right-side combination."""
    return Permission(scope=zone, operation=action)


@dataclass(frozen=True, order=True)
class Grant:
    """One concrete service/zone/action combination."""

    service: str
    zone: str
    action: str

    def as_combo(self) -> Combo:
        return Permission(scope=self.zone, operation=self.action)

    def label(self) -> str:
        return f'{self.service}·{self.zone}·{self.action}'

    def to_dict(self) -> dict[str, str]:
        return {'service': self.service, 'zone': self.zone, 'action': self.action}

    @classmethod
    def from_dict(cls, raw: dict[str, str]) -> 'Grant':
        return cls(service=raw['service'], zone=raw['zone'], action=raw['action'])


def grant(service: str, zone: str, action: str) -> Grant:
    return Grant(service=service, zone=zone, action=action)


@dataclass(frozen=True)
class PlateSpec:
    """An engraved plate design: left markers and right combinations."""

    plate_id: str
    markers: tuple[str, ...]
    combos: tuple[Combo, ...]
    label: str = ''

    @classmethod
    def create(
        cls,
        plate_id: str,
        markers: list[str] | tuple[str, ...] | set[str] | frozenset[str],
        combos: list[Combo] | tuple[Combo, ...] | set[Combo] | frozenset[Combo],
        label: str = '',
    ) -> 'PlateSpec':
        marker_tuple = tuple(sorted(set(markers)))
        combo_tuple = tuple(sorted(set(combos), key=lambda p: (p.scope, p.operation)))
        return cls(plate_id=plate_id, markers=marker_tuple, combos=combo_tuple, label=label)

    @property
    def marker_set(self) -> frozenset[str]:
        return frozenset(self.markers)

    @property
    def combo_set(self) -> frozenset[Combo]:
        return frozenset(self.combos)

    def effective_grants(self) -> frozenset[Grant]:
        """Every concrete pairing the plate physically releases.

        This is the Cartesian expansion of the two engraved sides.  The plate
        never lists per-service rows, so pairings that were never named as
        targets still ride along whenever both sides share the plate.
        """
        return frozenset(
            Grant(service=service, zone=item.scope, action=item.operation)
            for service in self.markers
            for item in self.combos
        )

    def matches(self, target: Grant) -> bool:
        return target.service in self.marker_set and target.as_combo() in self.combo_set

    def to_dict(self) -> dict:
        return {
            'plate_id': self.plate_id,
            'label': self.label,
            'markers': list(self.markers),
            'combos': [{'scope': p.scope, 'operation': p.operation} for p in self.combos],
        }

    @classmethod
    def from_dict(cls, raw: dict) -> 'PlateSpec':
        return cls.create(
            plate_id=raw['plate_id'],
            markers=raw['markers'],
            combos=[Permission(scope=c['scope'], operation=c['operation']) for c in raw['combos']],
            label=raw.get('label', ''),
        )


class Gate(str, Enum):
    """Outcome gates of one workshop job, in evaluation order."""

    OK = 'produced'
    POWER_OFF = 'power_off'
    CARD_TICKET_MISMATCH = 'card_ticket_mismatch'
    TICKET_INVALID = 'ticket_not_qualified'
    INTAKE_DENIED = 'intake_not_eligible'
    NO_PLATE = 'no_plate'
    CABINET_SEALED = 'cabinet_sealed'
    AUTHORITY_REVOKED = 'authority_revoked'


@dataclass(frozen=True)
class Ticket:
    """A job ticket (作业票) paired with the service card actually delivered."""

    ticket_id: str
    order_id: str
    holder: str
    service: str
    zone: str
    action: str
    piece_id: str
    qualified: bool = True
    on_duty: bool = True
    intake_eligible: bool = True

    @property
    def grant(self) -> Grant:
        return Grant(self.service, self.zone, self.action)


@dataclass(frozen=True)
class WorkOrder:
    """A signed/accepted customer work order, including prior workpieces."""

    order_id: str
    ticket_id: str
    holder: str
    grant: Grant
    piece_id: str
    accepted_beat: int
    origin: str = 'prior'  # 'prior' = accepted before opening, 'new' = this beat
    note: str = ''


@dataclass(frozen=True)
class Artifact:
    """A readable result left for the ticket holder."""

    artifact_id: str
    order_id: str
    kind: str
    piece_id: str
    result_path: Path
    receipt_path: Path
    readback_ok: bool
    record: dict


@dataclass
class ProcessResult:
    """The recorded outcome of running one ticket through the workshop."""

    beat: int
    ticket: Ticket
    card_service: str
    gate: Gate
    produced: bool
    permitted_by: tuple[str, ...]
    detail: str
    artifact: Artifact | None = None
    at: str = ''

    def to_dict(self) -> dict:
        return {
            'beat': self.beat,
            'order_id': self.ticket.order_id,
            'ticket_id': self.ticket.ticket_id,
            'holder': self.ticket.holder,
            'grant': self.ticket.grant.to_dict(),
            'card_service': self.card_service,
            'gate': self.gate.value,
            'produced': self.produced,
            'permitted_by': list(self.permitted_by),
            'detail': self.detail,
            'artifact': None
            if self.artifact is None
            else {
                'artifact_id': self.artifact.artifact_id,
                'kind': self.artifact.kind,
                'result_path': str(self.artifact.result_path),
                'receipt_path': str(self.artifact.receipt_path),
                'readback_ok': self.artifact.readback_ok,
            },
            'at': self.at,
        }


@dataclass(frozen=True)
class SwapRecord:
    """One plate pull/replace event.  Exactly one slot may change per beat."""

    beat: int
    slot: int
    action: str  # 'pull_out' or 'replace_with'
    old_plate_id: str | None
    new_plate_id: str | None
    old_spec: dict | None
    new_spec: dict | None
    reason: str
    actor: str
    at: str

    def to_dict(self) -> dict:
        return {
            'beat': self.beat,
            'slot': self.slot,
            'action': self.action,
            'old_plate_id': self.old_plate_id,
            'new_plate_id': self.new_plate_id,
            'old_spec': self.old_spec,
            'new_spec': self.new_spec,
            'reason': self.reason,
            'actor': self.actor,
            'at': self.at,
        }


@dataclass
class DebtItem:
    """A signed/accepted order that did not get its result this beat."""

    order_id: str
    holder: str
    grant: Grant
    reason: str
    gate: str
    beat: int

    def to_dict(self) -> dict:
        return {
            'order_id': self.order_id,
            'holder': self.holder,
            'grant': self.grant.to_dict(),
            'reason': self.reason,
            'gate': self.gate,
            'beat': self.beat,
        }


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ''

    def to_dict(self) -> dict:
        return {'name': self.name, 'ok': self.ok, 'detail': self.detail}
