"""Behavioral tests for the plate-review / workshop simulation.

Run from /workspace:

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from platework.authority import load_authority
from platework.demo import (
    BASE_GRANTS,
    REVOKED_GRANTS,
    CROSS_GRANTS,
    OVERFLOW_GRANTS,
    BASE_JOBS,
    P_M1_JIA,
    P_M1_YI,
    P_M2_SAMPLE,
    P_M2_SEAL,
    run_demo,
)
from platework.drill import build_debts, verify_scope_stopped
from platework.layout import assess_pull_options, best_pull_option, design_layout
from platework.model import Gate, PlateSpec, Ticket, combo, grant
from platework.review import review_plate
from platework.workshop import InputLog, PlateRejectedError, Workshop

EXAMPLES = Path(__file__).resolve().parent.parent / 'examples'


def load_jobs(name: str):
    from platework.model import Grant
    return [Grant.from_dict(item) for item in json.loads((EXAMPLES / name).read_text('utf-8'))]


def load_plate(name: str) -> PlateSpec:
    return PlateSpec.from_dict(json.loads((EXAMPLES / name).read_text('utf-8')))


def make_workshop(tmp: Path, authority, plates, sealed=None, intake=(),
                  review_authority=None):
    log = InputLog(tmp / 'logs' / 'input-log.jsonl')
    ws = Workshop(
        name='test-workshop', authority=authority, artifact_root=tmp / 'artifacts',
        log=log, sealed_zones=sealed or {}, intake_ticket_ids=set(intake), beat=1,
    )
    review_auth = review_authority or authority
    for slot, plate in enumerate(plates):
        ws.install(slot, plate, review_plate(plate, review_auth))
    return ws


def ticket(order='WO-T1', tid='T-T1', holder='乙持单人·乙-07', g=None, piece='SP-1', **kw):
    g = g or grant('乙', '西柜', '取样')
    return Ticket(ticket_id=tid, order_id=order, holder=holder, service=g.service,
                  zone=g.zone, action=g.action, piece_id=piece, **kw)


class ReviewDeskTests(unittest.TestCase):
    def setUp(self):
        self.auth = load_authority(BASE_GRANTS)

    def test_trap_plate_cross_expansion_blocks_yi_seal(self):
        plate = load_plate('plate-bad-base.json')
        review = review_plate(plate, self.auth, intended=BASE_JOBS)
        self.assertFalse(review.approved)
        self.assertEqual([grant('乙', '西柜', '封存')], list(review.unauthorized))
        self.assertIn(grant('乙', '西柜', '封存'), review.ride_along)
        self.assertEqual(4, len(review.effective_grants))

    def test_canonical_plates_are_legal(self):
        for plate, targets in [
            (P_M1_JIA, [grant('甲', '西柜', '取样'), grant('甲', '西柜', '封存')]),
            (P_M1_YI, [grant('乙', '西柜', '取样')]),
            (P_M2_SAMPLE, [grant('甲', '西柜', '取样'), grant('乙', '西柜', '取样')]),
            (P_M2_SEAL, [grant('甲', '西柜', '封存')]),
        ]:
            review = review_plate(plate, self.auth, intended=targets)
            self.assertTrue(review.approved, msg=review.reasons)

    def test_revoked_catalog_makes_yi_sample_unauthorized(self):
        revoked = load_authority(REVOKED_GRANTS)
        self.assertFalse(revoked.allows(grant('乙', '西柜', '取样')))
        review = review_plate(P_M1_YI, revoked, intended=[grant('乙', '西柜', '取样')])
        self.assertFalse(review.approved)
        self.assertEqual([grant('乙', '西柜', '取样')], list(review.unauthorized))

    def test_cross_bad_plate_names_two_unauthorized_crossings(self):
        auth_cross = load_authority(CROSS_GRANTS)
        review = review_plate(load_plate('plate-bad-cross.json'), auth_cross)
        self.assertFalse(review.approved)
        self.assertEqual(
            {grant('丙', '北柜', '封存'), grant('戊', '东柜', '封存')},
            set(review.unauthorized),
        )


class LayoutSolverTests(unittest.TestCase):
    def test_two_strategies_cover_base_jobs_with_two_plates(self):
        auth = load_authority(BASE_GRANTS)
        for strategy in ('by-service', 'by-process', 'auto'):
            plan = design_layout(BASE_JOBS, auth, 2, strategy, 'T')
            self.assertTrue(plan.feasible, msg=strategy)
            self.assertTrue(plan.approved)
            self.assertLessEqual(len(plan.placements), 2)
            self.assertEqual(frozenset(BASE_JOBS), plan.covered)

    def test_three_services_cross_permissions_fit_two_plates(self):
        auth = load_authority(CROSS_GRANTS)
        jobs = load_jobs('cross-jobs.json')
        plan = design_layout(jobs, auth, 2, 'auto', 'C')
        self.assertTrue(plan.feasible, plan.to_dict())
        self.assertEqual(2, len(plan.placements))
        self.assertEqual(frozenset(jobs), plan.covered)
        # The solver's grouped plates must actually carry the cross grants.
        union = frozenset().union(*(p.plate.effective_grants() for p in plan.placements))
        self.assertIn(grant('丁', '东柜', '封存'), union)
        self.assertIn(grant('丁', '北柜', '封存'), union)

    def test_overflow_reports_shortfall_and_minimum_three(self):
        auth = load_authority(OVERFLOW_GRANTS)
        jobs = load_jobs('overflow-jobs.json')
        plan = design_layout(jobs, auth, 2, 'auto', 'O')
        self.assertFalse(plan.feasible)
        self.assertEqual(1, len(plan.uncovered))
        self.assertEqual(3, plan.min_plates_needed)
        self.assertGreaterEqual(len(plan.conflicts), 2)

    def test_promise_assessment_l_shape_tradeoff(self):
        auth = load_authority(BASE_GRANTS)
        sample_scope = tuple(g for g in auth.all_grants() if g.action == '取样')
        # Service layout: one pull stops all of 甲 and protects 乙 sampling.
        opts = assess_pull_options([P_M1_JIA, P_M1_YI], auth.grants_of('甲'),
                                    [grant('乙', '西柜', '取样')])
        best = best_pull_option(opts, [grant('乙', '西柜', '取样')])
        self.assertEqual(0, best.slot)
        self.assertTrue(best.scope_all_stopped)
        self.assertTrue(all(best.protected_covered.values()))
        # Process layout: one pull stops all sampling and protects 甲 sealing.
        opts2 = assess_pull_options([P_M2_SAMPLE, P_M2_SEAL], sample_scope,
                                    [grant('甲', '西柜', '封存')])
        best2 = best_pull_option(opts2, [grant('甲', '西柜', '封存')])
        self.assertEqual(0, best2.slot)
        self.assertTrue(best2.scope_all_stopped)
        self.assertTrue(best2.protected_covered['甲·西柜·封存'])


class WorkshopGateTests(unittest.TestCase):
    def test_yi_samples_for_real_with_readable_artifact(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            auth = load_authority(BASE_GRANTS)
            ws = make_workshop(tmp, auth, [P_M1_JIA, P_M1_YI], intake={'T-B'})
            result = ws.process('乙', ticket(tid='T-B', order='WO-B'))
            self.assertTrue(result.produced)
            self.assertEqual(Gate.OK, result.gate)
            self.assertEqual(('PL-M1-YI',), result.permitted_by)
            self.assertIsNotNone(result.artifact)
            self.assertTrue(result.artifact.readback_ok)
            text = result.artifact.result_path.read_text('utf-8')
            self.assertIn('SMP-WO-B-01', text)
            self.assertIn('乙持单人·乙-07', text)
            self.assertTrue(result.artifact.receipt_path.exists())

    def test_revoked_authority_blocks_signout_even_when_plate_matches(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            auth = load_authority(REVOKED_GRANTS)
            base = load_authority(BASE_GRANTS)
            # The physical plates were engraved/approved under the old catalog.
            ws = make_workshop(tmp, auth, [P_M1_JIA, P_M1_YI], intake={'T-R'},
                               review_authority=base)
            result = ws.process('乙', ticket(tid='T-R', order='WO-R'))
            self.assertEqual(Gate.AUTHORITY_REVOKED, result.gate)
            self.assertFalse(result.produced)
            self.assertEqual(('PL-M1-YI',), result.permitted_by)
            self.assertEqual([], list(ws.store.root.glob('WO-R*')))

    def test_sealed_cabinet_blocks_and_reopen_recovers(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            auth = load_authority(BASE_GRANTS)
            ws = make_workshop(tmp, auth, [P_M1_JIA, P_M1_YI],
                               sealed={'西柜': '封检'}, intake={'T-C'})
            t = ticket(tid='T-C', order='WO-C')
            blocked = ws.process('乙', t)
            self.assertEqual(Gate.CABINET_SEALED, blocked.gate)
            self.assertFalse(blocked.produced)
            self.assertEqual([], list(ws.store.root.glob('WO-C*')))
            ws.open_zone('西柜')
            recovered = ws.process('乙', t)
            self.assertTrue(recovered.produced)
            self.assertTrue(recovered.artifact.readback_ok)

    def test_power_off_freezes_all_jobs(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            auth = load_authority(BASE_GRANTS)
            ws = make_workshop(tmp, auth, [P_M1_JIA, P_M1_YI],
                               intake={'T-P1', 'T-P2'})
            ws.set_power(False, '紧急断电')
            r1 = ws.process('乙', ticket(tid='T-P1', order='WO-P1'))
            r2 = ws.process('甲', ticket(tid='T-P2', order='WO-P2',
                                          holder='甲持单人·甲-01',
                                          g=grant('甲', '西柜', '封存'), piece='SP-P2'))
            self.assertTrue(all(r.gate == Gate.POWER_OFF and not r.produced for r in (r1, r2)))
            orders = [
                WorkOrderLite('WO-P1', '乙'),
                WorkOrderLite('WO-P2', '甲'),
            ]
            debts = build_debts(ws, orders)  # type: ignore[arg-type]
            self.assertEqual(2, len(debts))
            self.assertTrue(all(d.gate == 'power_off' for d in debts))

    def test_bad_plate_cannot_be_installed(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            auth = load_authority(BASE_GRANTS)
            log = InputLog(tmp / 'log.jsonl')
            ws = Workshop(name='g', authority=auth, artifact_root=tmp / 'art', log=log)
            bad = load_plate('plate-bad-base.json')
            review = review_plate(bad, auth, intended=BASE_JOBS)
            with self.assertRaises(PlateRejectedError):
                ws.install(0, bad, review)
            self.assertIsNone(ws.machine.slots[0])


class WorkOrderLite:
    """Minimal order stand-in compatible with build_debts."""

    def __init__(self, order_id: str, holder: str):
        self.order_id = order_id
        self.holder = holder
        self.grant = grant('乙', '西柜', '取样')
        self.beat = 1


class DrillVerificationTests(unittest.TestCase):
    def test_d1_style_swap_stops_service_and_protects_yi(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            auth = load_authority(BASE_GRANTS)
            ws = make_workshop(tmp, auth, [P_M1_JIA, P_M1_YI],
                               intake={'T-YI', 'T-JS', 'T-JF'})
            ws.beat = 1
            swap = ws.swap(0, None, '甲退约拔甲板')
            self.assertEqual('PL-M1-JIA', swap.old_plate_id)
            yi = ws.process('乙', ticket(tid='T-YI', order='WO-YI'))
            jia_s = ws.process('甲', ticket(tid='T-JS', order='WO-JS',
                                            holder='甲持单人·甲-03',
                                            g=grant('甲', '西柜', '取样'), piece='SP-JS'))
            jia_f = ws.process('甲', ticket(tid='T-JF', order='WO-JF',
                                            holder='甲持单人·甲-01',
                                            g=grant('甲', '西柜', '封存'), piece='SP-JF'))
            stop = verify_scope_stopped(ws, auth.grants_of('甲'))
            self.assertTrue(stop.all_stopped)
            self.assertTrue(yi.produced and yi.artifact.readback_ok)
            self.assertEqual(Gate.NO_PLATE, jia_s.gate)
            self.assertEqual(Gate.NO_PLATE, jia_f.gate)


class FullDemoIntegrationTests(unittest.TestCase):
    def test_run_demo_all_checks_and_artifacts(self):
        with tempfile.TemporaryDirectory() as td:
            result = run_demo(td)
            failed = [f'{c.name}: {c.detail}' for c in result.checks if not c.ok]
            self.assertTrue(result.all_checks_passed, msg='\n'.join(failed))
            root = Path(td)
            self.assertTrue((root / '报告.md').exists())
            summary = json.loads((root / 'run-summary.json').read_text('utf-8'))
            self.assertTrue(summary['all_checks_passed'])
            sample = root / 'artifacts' / 'trial' / 'WO-TRIAL-B-S.sample.txt'
            self.assertIn('SMP-WO-TRIAL-B-S-01', sample.read_text('utf-8'))
            seal = root / 'artifacts' / 'drill-d2-process-sample-stop' / 'WO-D2-JIA-FBUY.seal.txt'
            self.assertIn('SEAL-WO-D2-JIA-FBUY-01', seal.read_text('utf-8'))
            log_text = (root / 'logs' / 'input-log.jsonl').read_text('utf-8')
            self.assertIn('PL-M1-JIA', log_text)
            self.assertIn('PL-M2-SAMPLE', log_text)
            self.assertIn('"kind": "power_off"', log_text)
            matrix = json.loads((root / 'drills' / 'promise-matrix.json').read_text('utf-8'))
            self.assertTrue(matrix['M1-service-layout|甲退约(服务级)']['promiseable_with_one_swap'])
            self.assertFalse(matrix['M1-service-layout|取样停用(工序级)']['promiseable_with_one_swap'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
