"""The plate-review desk (审版席).

For every proposed plate the review computes the concrete combinations the
plate will release by the same cross-product rule the machine uses, names the
combinations that ride along without being targeted, and checks every released
pair against the service's real catalog authority.  A plate that releases any
combination outside the catalog authority is rejected (不越权 is a hard rule).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .authority import Authority
from .model import Grant, PlateSpec


@dataclass(frozen=True)
class PlateReview:
    plate: PlateSpec
    authority_revision: str
    intended: tuple[Grant, ...]
    effective_grants: tuple[Grant, ...]
    ride_along: tuple[Grant, ...]
    unauthorized: tuple[Grant, ...]
    approved: bool
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            'plate_id': self.plate.plate_id,
            'label': self.plate.label,
            'authority_revision': self.authority_revision,
            'engraved': self.plate.to_dict(),
            'intended': [g.to_dict() for g in self.intended],
            'effective_grants': [g.to_dict() for g in self.effective_grants],
            'ride_along': [g.to_dict() for g in self.ride_along],
            'unauthorized': [g.to_dict() for g in self.unauthorized],
            'approved': self.approved,
            'reasons': list(self.reasons),
            'warnings': list(self.warnings),
        }

    def explain_lines(self) -> list[str]:
        """Human-readable explanation for the review record / report."""
        p = self.plate
        lines = [
            f"拟刻板 {p.plate_id}（{p.label or '无标注'}）",
            '  左刻服务标记：' + ('、'.join(p.markers) if p.markers else '（空）'),
            '  右刻柜区动作组合：'
            + ('、'.join(f'{c.scope}·{c.operation}' for c in p.combos) if p.combos else '（空）'),
            f'  按同板交叉规则实际放行 {len(self.effective_grants)} 个具体搭配：',
        ]
        for g in self.effective_grants:
            tag = '越权' if g in self.unauthorized else ('跟放' if g in self.ride_along else '目标')
            lines.append(f'    - {g.label()}  [{tag}]')
        if self.ride_along:
            lines.append(
                '  虽未单列目标却跟着放行：' + '、'.join(g.label() for g in self.ride_along)
            )
        if self.unauthorized:
            lines.append('  对照角色目录实权（revision=' + self.authority_revision + '）：')
            for g in self.unauthorized:
                lines.append(
                    f'    ✗ {g.label()} 不在 {g.service} 经角色引用得到的实权内，刻此板即越权'
                )
            lines.append('  审版结论：驳回，不得制板、不得装板。')
        else:
            if self.ride_along:
                lines.append(
                    '  跟放搭配均在目录实权内，准予刻制；但请持单人知悉这些搭配也会被该板放行。'
                )
            lines.append('  审版结论：通过，可制板并送工坊安装。')
        return lines


def review_plate(
    plate: PlateSpec,
    authority: Authority,
    intended: list[Grant] | tuple[Grant, ...] | frozenset[Grant] = (),
) -> PlateReview:
    """Review one proposed plate against current catalog authority."""
    intended_set = frozenset(intended)
    effective = frozenset(plate.effective_grants())
    unauthorized = tuple(
        sorted((g for g in effective if not authority.allows(g)), key=lambda g: g.label())
    )
    ride_along = tuple(
        sorted((g for g in effective if g not in intended_set), key=lambda g: g.label())
    )
    reasons: list[str] = []
    warnings: list[str] = []
    if unauthorized:
        reasons.append(
            '板的交叉展开包含角色目录未授予的搭配：'
            + '、'.join(g.label() for g in unauthorized)
        )
    if not plate.markers or not plate.combos:
        reasons.append('板的左侧标记或右侧组合为空，机器不会放行任何作业')
    if ride_along and not unauthorized:
        warnings.append(
            '存在未作为送审目标、但会同板放行的搭配：' + '、'.join(g.label() for g in ride_along)
        )
    approved = not unauthorized and bool(plate.markers) and bool(plate.combos)
    return PlateReview(
        plate=plate,
        authority_revision=authority.revision,
        intended=tuple(sorted(intended_set, key=lambda g: g.label())),
        effective_grants=tuple(sorted(effective, key=lambda g: g.label())),
        ride_along=ride_along,
        unauthorized=unauthorized,
        approved=approved,
        reasons=tuple(reasons),
        warnings=tuple(warnings),
    )
