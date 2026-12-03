"""Emergency-beat verification and debt ledger.

After a beat with one plate swap and new workpiece processing, the drill checks:

* every combination the withdrawal scope requires stopped is no longer released
  by the plates currently installed;
* signed/accepted orders belonging to other clients were really completed
  (artifact on disk and read back);
* every unfinished accepted order is recorded as a debt owed to its holder.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import DebtItem, Grant, ProcessResult, WorkOrder
from .workshop import Workshop


@dataclass(frozen=True)
class StopCheck:
    required: tuple[Grant, ...]
    still_permitted: tuple[Grant, ...]
    all_stopped: bool

    def to_dict(self) -> dict:
        return {
            'required_stopped': [g.to_dict() for g in self.required],
            'still_permitted': [g.to_dict() for g in self.still_permitted],
            'all_stopped': self.all_stopped,
        }


def verify_scope_stopped(workshop: Workshop, required_stopped) -> StopCheck:
    required = tuple(sorted(set(required_stopped), key=lambda g: g.label()))
    still = tuple(
        g for g in required if workshop.machine.matching_plates(g)
    )
    return StopCheck(
        required=required,
        still_permitted=tuple(sorted(still, key=lambda g: g.label())),
        all_stopped=not still,
    )


def build_debts(workshop: Workshop, orders: list[WorkOrder]) -> list[DebtItem]:
    """One debt row per accepted order without a produced result in the log."""
    debts: list[DebtItem] = []
    for order in sorted(orders, key=lambda o: o.order_id):
        latest = workshop.latest_for_order(order.order_id)
        if latest is not None and latest.produced:
            continue
        if latest is None:
            debts.append(
                DebtItem(
                    order_id=order.order_id,
                    holder=order.holder,
                    grant=order.grant,
                    reason='本拍未送检/未办',
                    gate='not_processed',
                    beat=workshop.beat,
                )
            )
            continue
        reason = latest.detail
        debts.append(
            DebtItem(
                order_id=order.order_id,
                holder=order.holder,
                grant=order.grant,
                reason=reason,
                gate=latest.gate.value,
                beat=latest.beat,
            )
        )
    return debts


def completed_order_ids(workshop: Workshop, orders: list[WorkOrder]) -> list[str]:
    done = []
    for order in orders:
        latest = workshop.latest_for_order(order.order_id)
        if latest is not None and latest.produced and latest.artifact is not None:
            if latest.artifact.readback_ok:
                done.append(order.order_id)
    return sorted(done)


def result_summary(results: list[ProcessResult]) -> list[dict]:
    return [r.to_dict() for r in results]
