"""The card machine and the workshop that opens with the plates actually fitted.

The machine itself has exactly one decision rule and no per-person or
per-action veto switch: a concrete request moves iff some *currently installed*
same-slot plate carries both the service marker and the zone/action combo.
Power-off freezes the machine entirely.

The workshop layers independent business gates around the machine:
card/ticket identity, ticket duty qualification, intake eligibility, sealed
cabinets, and the current role-catalog authority used at sign-out.  All inputs
and every plate swap are appended to an append-only JSONL input log.
"""

from __future__ import annotations

import json
from pathlib import Path

from .authority import Authority
from .lab import ArtifactStore, PieceLab, now_stamp
from .model import (
    Gate,
    Grant,
    PlateSpec,
    ProcessResult,
    SwapRecord,
    Ticket,
)
from .review import PlateReview


class InputLog:
    """Append-only log of inputs (cards, tickets, swaps, power events)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.records: list[dict] = []

    def append(self, kind: str, **payload) -> dict:
        record = {'seq': len(self.records) + 1, 'at': now_stamp(), 'kind': kind, **payload}
        self.records.append(record)
        with self.path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + '\n')
        return record

    def swaps(self) -> list[dict]:
        return [r for r in self.records if r['kind'] == 'plate_swap']


class CardMachine:
    """Two replaceable plate slots; the physical matcher."""

    SLOT_COUNT = 2

    def __init__(self, plates: list[PlateSpec | None] | None = None):
        self.slots: list[PlateSpec | None] = list(plates or [None, None])
        if len(self.slots) != self.SLOT_COUNT:
            raise ValueError('the machine has exactly two plate slots')
        self.power_on = True

    def matching_plates(self, target: Grant) -> list[PlateSpec]:
        if not self.power_on:
            return []
        return [plate for plate in self.slots if plate is not None and plate.matches(target)]

    def permits(self, target: Grant) -> bool:
        return bool(self.matching_plates(target))

    def installed_ids(self) -> list[str | None]:
        return [plate.plate_id if plate is not None else None for plate in self.slots]

    def effective_union(self) -> frozenset[Grant]:
        union: set[Grant] = set()
        for plate in self.slots:
            if plate is not None:
                union |= plate.effective_grants()
        return frozenset(union)


class PlateRejectedError(ValueError):
    """Raised when the workshop is asked to install a plate that failed review."""


class Workshop:
    def __init__(
        self,
        *,
        name: str,
        authority: Authority,
        artifact_root: str | Path,
        log: InputLog,
        sealed_zones: dict[str, str] | None = None,
        intake_ticket_ids: set[str] | None = None,
        plates: list[PlateSpec | None] | None = None,
        lab: PieceLab | None = None,
        beat: int = 0,
    ):
        self.name = name
        self.authority = authority
        self.machine = CardMachine(plates)
        self.store = ArtifactStore(artifact_root)
        self.lab = lab or PieceLab()
        self.log = log
        self.sealed_zones: dict[str, str] = dict(sealed_zones or {})
        self.intake_ticket_ids: set[str] = set(intake_ticket_ids or set())
        self.beat = beat
        self.results: list[ProcessResult] = []
        self.swaps: list[SwapRecord] = []

    # -- state changes -------------------------------------------------------

    def advance(self, beat: int) -> None:
        self.beat = beat

    def register_intake(self, ticket_id: str) -> None:
        self.intake_ticket_ids.add(ticket_id)

    def seal_zone(self, zone: str, reason: str) -> None:
        self.sealed_zones[zone] = reason
        self.log.append('cabinet_sealed', zone=zone, reason=reason)

    def open_zone(self, zone: str) -> None:
        self.sealed_zones.pop(zone, None)
        self.log.append('cabinet_opened', zone=zone)

    def set_power(self, on: bool, reason: str) -> None:
        self.machine.power_on = on
        self.log.append('power_' + ('on' if on else 'off'), reason=reason,
                        installed_plates=self.machine.installed_ids())

    def install(self, slot: int, plate: PlateSpec, review: PlateReview | None = None,
               reason: str = '核准版式送工坊安装') -> None:
        if not 0 <= slot < CardMachine.SLOT_COUNT:
            raise IndexError('plate slot must be 0 or 1')
        if review is not None and not review.approved:
            raise PlateRejectedError(
                f'plate {plate.plate_id} failed review and must not be installed: '
                + '; '.join(review.reasons)
            )
        old = self.machine.slots[slot]
        self.machine.slots[slot] = plate
        self.log.append(
            'plate_install',
            slot=slot,
            old_plate_id=old.plate_id if old else None,
            new_plate_id=plate.plate_id,
            plate_spec=plate.to_dict(),
            reason=reason,
        )

    def swap(self, slot: int, new_plate: PlateSpec | None, reason: str,
             actor: str = '场地值班') -> SwapRecord:
        """Pull one plate and optionally fit a replacement (one slot, one beat)."""
        if not 0 <= slot < CardMachine.SLOT_COUNT:
            raise IndexError('plate slot must be 0 or 1')
        old = self.machine.slots[slot]
        record = SwapRecord(
            beat=self.beat,
            slot=slot,
            action='replace_with' if new_plate is not None else 'pull_out',
            old_plate_id=old.plate_id if old else None,
            new_plate_id=new_plate.plate_id if new_plate is not None else None,
            old_spec=old.to_dict() if old else None,
            new_spec=new_plate.to_dict() if new_plate is not None else None,
            reason=reason,
            actor=actor,
            at=now_stamp(),
        )
        self.machine.slots[slot] = new_plate
        self.swaps.append(record)
        self.log.append('plate_swap', **record.to_dict())
        return record

    # -- job processing ------------------------------------------------------

    def process(self, card_service: str, ticket: Ticket) -> ProcessResult:
        """Identify the delivered card/ticket and run one job through all gates."""
        target = ticket.grant
        self.log.append(
            'job_input',
            card_service=card_service,
            ticket=ticket.to_dict() if hasattr(ticket, 'to_dict') else {
                'ticket_id': ticket.ticket_id, 'order_id': ticket.order_id,
                'holder': ticket.holder, 'service': ticket.service,
                'zone': ticket.zone, 'action': ticket.action,
            },
            beat=self.beat,
        )

        def deny(gate: Gate, detail: str, permitted=()) -> ProcessResult:
            result = ProcessResult(
                beat=self.beat, ticket=ticket, card_service=card_service,
                gate=gate, produced=False, permitted_by=tuple(p.plate_id for p in permitted),
                detail=detail, at=now_stamp(),
            )
            self.results.append(result)
            self.log.append('job_blocked', result=result.to_dict())
            return result

        def produce(permitted: list[PlateSpec]) -> ProcessResult:
            kind, record = self.lab.operate(ticket)
            artifact = self.store.deliver(ticket, kind, record)
            result = ProcessResult(
                beat=self.beat, ticket=ticket, card_service=card_service,
                gate=Gate.OK, produced=True,
                permitted_by=tuple(p.plate_id for p in permitted),
                detail=f'{ticket.action}已在{ticket.zone}完成，结果 {artifact.artifact_id} '
                       f'已落盘并回读校验={artifact.readback_ok}',
                artifact=artifact, at=now_stamp(),
            )
            self.results.append(result)
            self.log.append('job_produced', result=result.to_dict())
            return result

        # 0. Emergency power: the whole machine is frozen, every job waits.
        if not self.machine.power_on:
            return deny(
                Gate.POWER_OFF,
                '紧急断电：制卡机停机，本拍所有未办工单等待，不计任何客户开工',
            )

        # 1. The actually delivered service card must match the ticket service.
        if card_service != ticket.service:
            return deny(
                Gate.CARD_TICKET_MISMATCH,
                f'到站服务牌标记为 {card_service!r}，作业票要求 {ticket.service!r}，不予识别',
            )

        # 2. Duty-qualified current ticket.
        if not ticket.qualified or not ticket.on_duty:
            return deny(
                Gate.TICKET_INVALID,
                f'作业票 {ticket.ticket_id} 不是当班合格作业票'
                f'（qualified={ticket.qualified}, on_duty={ticket.on_duty}）',
            )

        # 3. Independent intake eligibility.
        if not ticket.intake_eligible or ticket.ticket_id not in self.intake_ticket_ids:
            return deny(
                Gate.INTAKE_DENIED,
                f'作业票 {ticket.ticket_id} 没有收件资格（未通过收件登记）',
            )

        # 4. The machine decision: only plates actually installed now matter.
        permitted = self.machine.matching_plates(target)
        if not permitted:
            return deny(
                Gate.NO_PLATE,
                f'当前装入的板 {self.machine.installed_ids()} 均不放行 '
                f'{target.label()}；机器不动',
            )

        # 5. Independent cabinet availability (sealed for inspection etc.).
        if target.zone in self.sealed_zones:
            return deny(
                Gate.CABINET_SEALED,
                f'{target.zone} 当前封停（{self.sealed_zones[target.zone]}），'
                f'虽有板放行也取不到{ticket.action}结果',
                permitted=permitted,
            )

        # 6. Current role-catalog real authority at sign-out.
        if not self.authority.allows(target):
            return deny(
                Gate.AUTHORITY_REVOKED,
                f'角色目录 revision={self.authority.revision} 已无 {target.label()} 的实权，'
                f'不能照旧签出',
                permitted=permitted,
            )

        # 7. Run the simulated operation and leave a readable artifact.
        return produce(permitted)

    # -- reporting helpers ---------------------------------------------------

    def results_for_order(self, order_id: str) -> list[ProcessResult]:
        return [r for r in self.results if r.ticket.order_id == order_id]

    def latest_for_order(self, order_id: str) -> ProcessResult | None:
        rows = self.results_for_order(order_id)
        return rows[-1] if rows else None
