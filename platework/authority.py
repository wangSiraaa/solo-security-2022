"""Resolve the real authority of each service from the role catalog.

This reuses the original ``grantmap`` inventory and role-reference resolver:
a service's effective power is the union of permissions reachable through
its direct roles and every ``includes`` reference.  In the plate domain a
catalog ``Permission(scope=zone, operation=action)`` is exactly a right-side
cabinet/action combination.
"""

from __future__ import annotations

from pathlib import Path

from grantmap.inventory import Inventory, Permission, load as load_inventory
from grantmap.resolve import effective

from .model import Grant


class Authority:
    """Effective authority table: service -> frozen set of combinations."""

    def __init__(self, inventory: Inventory, table: dict[str, frozenset[Permission]],
                 sources: dict[str, dict[Permission, tuple[str, ...]]] | None = None):
        self.inventory = inventory
        self.revision = inventory.revision
        self.table = table
        self.sources = sources or {}

    def allows(self, target: Grant) -> bool:
        return Permission(scope=target.zone, operation=target.action) in self.table.get(
            target.service, frozenset()
        )

    def combos_of(self, service: str) -> frozenset[Permission]:
        return self.table.get(service, frozenset())

    def grants_of(self, service: str) -> frozenset[Grant]:
        return frozenset(
            Grant(service=service, zone=p.scope, action=p.operation)
            for p in self.combos_of(service)
        )

    def all_grants(self) -> frozenset[Grant]:
        return frozenset(g for service in self.table for g in self.grants_of(service))

    def explain(self, service: str) -> list[dict]:
        """Catalog-readable authority with the roles that define each perm."""
        rows = []
        for perm in sorted(self.combos_of(service), key=lambda p: (p.scope, p.operation)):
            rows.append(
                {
                    'zone': perm.scope,
                    'action': perm.operation,
                    'defining_roles': list(self.sources.get(service, {}).get(perm, ())),
                }
            )
        return rows

    def to_dict(self) -> dict:
        return {
            'revision': self.revision,
            'services': {
                name: [
                    {'zone': p.scope, 'action': p.operation,
                     'defining_roles': list(self.sources.get(name, {}).get(p, ()))}
                    for p in sorted(perms, key=lambda p: (p.scope, p.operation))
                ]
                for name, perms in sorted(self.table.items())
            },
        }


def load_authority(path: str | Path) -> Authority:
    inventory = load_inventory(Path(path))
    table: dict[str, frozenset[Permission]] = {}
    sources: dict[str, dict[Permission, tuple[str, ...]]] = {}
    for service_name in inventory.services:
        resolved = effective(inventory, service_name)
        table[service_name] = frozenset(resolved.keys())
        sources[service_name] = resolved
    return Authority(inventory=inventory, table=table, sources=sources)
