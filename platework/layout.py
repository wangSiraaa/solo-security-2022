"""Plate-layout design (配版).

A safe plate is a complete biclique ``markers x combos`` inside the catalog
authority relation.  The designer must cover every mandatory job with at most
two installed plates, and every plate's full cross expansion must stay inside
the real authority.  The solver enumerates job-to-plate assignments for the
small offline datasets and supports the two commercial splits:

* ``by-service``  - concentrate one service's whole authority on one plate,
  suited to a crew that may withdraw its contract at any time;
* ``by-process``  - group all users of one managed action/process on one plate,
  suited to a supervisor that may shut the process down suddenly;
* ``auto``        - search any <= ``max_plates`` safe layout, and fall back to
  a best-effort cover that names the accepted jobs that cannot be guaranteed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product

from .authority import Authority
from .model import Grant, PlateSpec
from .review import PlateReview, review_plate


@dataclass(frozen=True)
class PlatePlacement:
    plate: PlateSpec
    review: PlateReview
    jobs: tuple[Grant, ...]


@dataclass
class LayoutPlan:
    strategy: str
    max_plates: int
    jobs: tuple[Grant, ...]
    placements: tuple[PlatePlacement, ...]
    covered: frozenset[Grant]
    uncovered: tuple[Grant, ...]
    feasible: bool
    unauthorized_jobs: tuple[Grant, ...]
    min_plates_needed: int | None
    conflicts: tuple[tuple[Grant, Grant], ...] = ()

    @property
    def approved(self) -> bool:
        return bool(self.placements) and all(p.review.approved for p in self.placements)

    def plates(self) -> list[PlateSpec]:
        return [p.plate for p in self.placements]

    def to_dict(self) -> dict:
        return {
            'strategy': self.strategy,
            'max_plates': self.max_plates,
            'jobs': [g.to_dict() for g in self.jobs],
            'feasible': self.feasible,
            'covered': [g.to_dict() for g in sorted(self.covered, key=lambda g: g.label())],
            'uncovered': [g.to_dict() for g in self.uncovered],
            'unauthorized_jobs': [g.to_dict() for g in self.unauthorized_jobs],
            'min_plates_needed': self.min_plates_needed,
            'conflicts': [[a.to_dict(), b.to_dict()] for a, b in self.conflicts],
            'plates': [p.review.to_dict() for p in self.placements],
        }


def _canonical_jobs(jobs) -> tuple[Grant, ...]:
    return tuple(sorted(set(jobs), key=lambda g: g.label()))


def _conflict_pairs(jobs: tuple[Grant, ...], authority: Authority) -> tuple[tuple[Grant, Grant], ...]:
    """Pairs of jobs that cannot share one safe plate.

    Sharing builds S from both services and R from both combos, so the plate
    also releases the two cross pairings; if any cross pairing is not real
    authority, grouping them is rejected by review.
    """
    conflicts: list[tuple[Grant, Grant]] = []
    for i, a in enumerate(jobs):
        for b in jobs[i + 1:]:
            plate = PlateSpec.create(
                'conflict-check',
                markers={a.service, b.service},
                combos={a.as_combo(), b.as_combo()},
            )
            review = review_plate(plate, authority, intended=(a, b))
            if not review.approved:
                conflicts.append((a, b))
    return tuple(conflicts)


def _plan_from_groups(
    strategy: str,
    max_plates: int,
    jobs: tuple[Grant, ...],
    groups: list[list[Grant]],
    authority: Authority,
    prefix: str,
) -> LayoutPlan:
    placements: list[PlatePlacement] = []
    covered: set[Grant] = set()
    for index, group in enumerate(groups):
        if not group:
            continue
        ordered = tuple(sorted(group, key=lambda g: g.label()))
        plate = PlateSpec.create(
            f'{prefix}-P{index + 1}',
            markers={g.service for g in ordered},
            combos={g.as_combo() for g in ordered},
            label=f'{strategy} 版式第 {index + 1} 板',
        )
        review = review_plate(plate, authority, intended=ordered)
        placements.append(PlatePlacement(plate=plate, review=review, jobs=ordered))
        if review.approved:
            covered.update(ordered)
    uncovered = tuple(g for g in jobs if g not in covered)
    unauthorized_jobs = tuple(g for g in jobs if not authority.allows(g))
    feasible = not uncovered and len(placements) <= max_plates and all(
        p.review.approved for p in placements
    )
    return LayoutPlan(
        strategy=strategy,
        max_plates=max_plates,
        jobs=jobs,
        placements=tuple(placements),
        covered=frozenset(covered),
        uncovered=tuple(sorted(uncovered, key=lambda g: g.label())),
        feasible=feasible,
        unauthorized_jobs=unauthorized_jobs,
        min_plates_needed=None,
        conflicts=_conflict_pairs(jobs, authority),
    )


def design_by_service(
    jobs, authority: Authority, max_plates: int = 2, prefix: str = 'PL-SVC'
) -> LayoutPlan:
    """One plate per service, carrying that service's whole required authority."""
    ordered = _canonical_jobs(jobs)
    services = sorted({g.service for g in ordered})
    groups = [[g for g in ordered if g.service == service] for service in services]
    return _plan_from_groups('by-service', max_plates, ordered, groups, authority, prefix)


def design_by_process(
    jobs, authority: Authority, max_plates: int = 2, prefix: str = 'PL-PROC'
) -> LayoutPlan:
    """One plate per managed action/process, grouping all its users."""
    ordered = _canonical_jobs(jobs)
    actions = sorted({g.action for g in ordered})
    groups = [[g for g in ordered if g.action == action] for action in actions]
    return _plan_from_groups('by-process', max_plates, ordered, groups, authority, prefix)


def design_auto(
    jobs, authority: Authority, max_plates: int = 2, prefix: str = 'PL-AUTO'
) -> LayoutPlan:
    """Enumerate assignments of jobs to at most ``max_plates`` safe plates.

    Jobs may be left uncovered in the search so an impossible-but-accepted set
    yields a best-effort layout plus the exact jobs that cannot be guaranteed.
    """
    ordered = _canonical_jobs(jobs)
    n = len(ordered)
    best: LayoutPlan | None = None
    best_score: tuple | None = None

    # assignment value -1 = uncovered, 0..M-1 = plate group index
    for assignment in product(range(-1, max_plates), repeat=n):
        groups: list[list[Grant]] = [[] for _ in range(max_plates)]
        for job, group_index in zip(ordered, assignment):
            if group_index >= 0:
                groups[group_index].append(job)
        nonempty = [group for group in groups if group]
        plan = _plan_from_groups('auto', max_plates, ordered, nonempty, authority, prefix)
        if not all(p.review.approved for p in plan.placements):
            continue  # every installed plate must itself be non-越权
        covered_count = len(plan.covered)
        plate_count = len(plan.placements)
        effective_count = sum(len(p.plate.effective_grants()) for p in plan.placements)
        ride_count = sum(len(p.review.ride_along) for p in plan.placements)
        canonical = tuple(
            sorted(p.plate.plate_id + '|' + ','.join(p.plate.markers) + '|'
                   + ','.join(f'{c.scope}:{c.operation}' for c in p.plate.combos)
                   for p in plan.placements)
        )
        score = (covered_count, -plate_count, -effective_count, -ride_count, canonical)
        if best_score is None or score > best_score:
            best_score = score
            best = plan

    assert best is not None
    min_needed = _minimum_plates(ordered, authority)
    best.min_plates_needed = min_needed
    if not best.feasible:
        best.feasible = False
    return best


def _minimum_plates(jobs: tuple[Grant, ...], authority: Authority) -> int:
    """Smallest number of safe plates covering every job (singletons suffice)."""
    n = len(jobs)
    if n == 0:
        return 0
    for plate_count in range(1, n + 1):
        for assignment in product(range(plate_count), repeat=n):
            groups: list[list[Grant]] = [[] for _ in range(plate_count)]
            for job, index in zip(jobs, assignment):
                groups[index].append(job)
            ok = True
            for group in groups:
                if not group:
                    continue
                plate = PlateSpec.create(
                    f'min-{plate_count}',
                    markers={g.service for g in group},
                    combos={g.as_combo() for g in group},
                )
                if not review_plate(plate, authority, intended=tuple(group)).approved:
                    ok = False
                    break
            if ok:
                return plate_count
    return n


def design_layout(
    jobs,
    authority: Authority,
    max_plates: int = 2,
    strategy: str = 'auto',
    prefix: str = 'PL',
) -> LayoutPlan:
    """Entry point used by the review desk and the demo."""
    if strategy == 'by-service':
        return design_by_service(jobs, authority, max_plates, prefix=prefix)
    if strategy == 'by-process':
        return design_by_process(jobs, authority, max_plates, prefix=prefix)
    if strategy == 'auto':
        return design_auto(jobs, authority, max_plates, prefix=prefix)
    raise ValueError(f'unknown layout strategy: {strategy}')


@dataclass(frozen=True)
class PullOption:
    slot: int
    plate_id: str | None
    action: str
    still_permitted: tuple[Grant, ...]
    scope_all_stopped: bool
    protected_covered: dict[str, bool]

    def to_dict(self) -> dict:
        return {
            'slot': self.slot,
            'plate_id': self.plate_id,
            'action': self.action,
            'still_permitted': [g.to_dict() for g in self.still_permitted],
            'scope_all_stopped': self.scope_all_stopped,
            'protected_covered': self.protected_covered,
        }


def assess_pull_options(
    plates: list[PlateSpec | None],
    required_stopped,
    protected_jobs,
) -> list[PullOption]:
    """What one plate pull/replace per beat can achieve for a revocation scope.

    Evaluates the no-change baseline and pulling each occupied slot.  This is
    how the venue decides in advance which fast-withdrawal guarantees can be
    promised: a guarantee is promiseable only if one swap removes the whole
    required scope while every protected job still has a matching plate.
    """
    required = tuple(sorted(set(required_stopped), key=lambda g: g.label()))
    protected = tuple(sorted(set(protected_jobs), key=lambda g: g.label()))

    def union_matches(state: list[PlateSpec | None], target: Grant) -> PlateSpec | None:
        for plate in state:
            if plate is not None and plate.matches(target):
                return plate
        return None

    options: list[PullOption] = []

    def evaluate(slot: int | None, state: list[PlateSpec | None], action: str,
                 plate_id: str | None) -> PullOption:
        still = tuple(g for g in required if union_matches(state, g) is not None)
        protected_covered = {g.label(): union_matches(state, g) is not None for g in protected}
        return PullOption(
            slot=-1 if slot is None else slot,
            plate_id=plate_id,
            action=action,
            still_permitted=tuple(sorted(still, key=lambda g: g.label())),
            scope_all_stopped=not still,
            protected_covered=protected_covered,
        )

    options.append(evaluate(None, list(plates), 'no_swap_baseline', None))
    for slot, plate in enumerate(plates):
        if plate is None:
            continue
        state = list(plates)
        state[slot] = None
        options.append(evaluate(slot, state, f'pull_slot_{slot}', plate.plate_id))
    return options


def best_pull_option(options: list[PullOption], protected_jobs) -> PullOption:
    """Pick the one-swap action that stops the most scope while protecting jobs."""
    protected_labels = {g.label() for g in protected_jobs}
    candidates = [o for o in options if o.action != 'no_swap_baseline']
    if not candidates:
        return options[0]
    return max(
        candidates,
        key=lambda o: (
            len(o.still_permitted) == 0,
            all(o.protected_covered[label] for label in protected_labels),
            -len(o.still_permitted),
        ),
    )
