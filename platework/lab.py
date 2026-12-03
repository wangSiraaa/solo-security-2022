"""Local sample/seal laboratory and readable artifact store.

Everything is simulated on disk: a sampling job produces a sample result file
and a holder receipt, a sealing job produces an actual sealed-result record.
The store reads each result back and verifies the expected token so the demo can
prove the ticket holder has a genuinely readable artifact.  No external system
is touched.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .model import Artifact, Ticket


def now_stamp() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]


@dataclass
class PieceRecord:
    piece_id: str
    kind: str = '样片'
    state: str = 'received'  # received -> sampled -> sealed (or rechecked)
    history: list[dict] = field(default_factory=list)


class PieceLab:
    """Deterministic in-simulator operations on sample pieces."""

    def __init__(self) -> None:
        self.pieces: dict[str, PieceRecord] = {}
        self._counters: dict[str, int] = {}

    def _next_id(self, prefix: str, order_id: str) -> str:
        key = prefix
        self._counters[key] = self._counters.get(key, 0) + 1
        return f'{prefix}-{order_id}-{self._counters[key]:02d}'

    def _piece(self, piece_id: str) -> PieceRecord:
        if piece_id not in self.pieces:
            self.pieces[piece_id] = PieceRecord(piece_id=piece_id)
        return self.pieces[piece_id]

    def operate(self, ticket: Ticket) -> tuple[str, dict]:
        """Perform 取样 / 封存 / 复检 on the ticket's piece.

        Returns (artifact_kind, record).  Raises ValueError for unknown actions
        so a new action name in the generalized scenario is still handled
        explicitly rather than silently faked.
        """
        piece = self._piece(ticket.piece_id)
        before = piece.state
        stamp = now_stamp()
        seed = f'{ticket.order_id}|{ticket.ticket_id}|{ticket.service}|{ticket.zone}|{ticket.action}'
        if ticket.action == '取样':
            sample_id = self._next_id('SMP', ticket.order_id)
            payload = _fingerprint('sample:' + seed)
            record = {
                'operation': '取样',
                'result_id': sample_id,
                'piece_id': ticket.piece_id,
                'before_state': before,
                'after_state': 'sampled',
                'sample_payload': payload,
                'sampled_at': stamp,
                'service': ticket.service,
                'zone': ticket.zone,
                'holder': ticket.holder,
            }
            piece.state = 'sampled'
            piece.history.append({'at': stamp, 'action': '取样', 'result_id': sample_id})
            return 'sample', record
        if ticket.action == '封存':
            seal_id = self._next_id('SEAL', ticket.order_id)
            seal_mark = _fingerprint('seal:' + seed)
            record = {
                'operation': '封存',
                'result_id': seal_id,
                'seal_mark': seal_mark,
                'piece_id': ticket.piece_id,
                'before_state': before,
                'after_state': 'sealed',
                'sealed_at': stamp,
                'service': ticket.service,
                'zone': ticket.zone,
                'holder': ticket.holder,
            }
            piece.state = 'sealed'
            piece.history.append({'at': stamp, 'action': '封存', 'result_id': seal_id})
            return 'seal', record
        if ticket.action == '复检':
            check_id = self._next_id('CHK', ticket.order_id)
            verdict = '合格' if _fingerprint('recheck:' + seed) else '不合格'
            record = {
                'operation': '复检',
                'result_id': check_id,
                'verdict': verdict,
                'check_mark': _fingerprint('recheck:' + seed),
                'piece_id': ticket.piece_id,
                'before_state': before,
                'after_state': 'rechecked',
                'rechecked_at': stamp,
                'service': ticket.service,
                'zone': ticket.zone,
                'holder': ticket.holder,
            }
            piece.state = 'rechecked'
            piece.history.append({'at': stamp, 'action': '复检', 'result_id': check_id})
            return 'recheck', record
        raise ValueError(f'unsupported simulated action: {ticket.action!r}')


class ArtifactStore:
    """Write result files and holder receipts under an output root."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def deliver(self, ticket: Ticket, kind: str, record: dict) -> Artifact:
        order_id = ticket.order_id
        result_path = self.root / f'{order_id}.{kind}.txt'
        receipt_path = self.root / f'{order_id}.receipt.json'
        md_path = self.root / f'{order_id}.receipt.md'
        artifact_id = f'ART-{record["result_id"]}'

        title = {'sample': '样片取样结果', 'seal': '实封结果', 'recheck': '复检结果'}[kind]
        lines = [
            f'【{title}】',
            f'持单人：{ticket.holder}',
            f'作业单号：{order_id}（作业票 {ticket.ticket_id}）',
            f'服务标记：{ticket.service}',
            f'柜区：{ticket.zone}',
            f'动作：{ticket.action}',
            f'样片/工件编号：{ticket.piece_id}',
            f'结果编号：{record["result_id"]}',
        ]
        if kind == 'sample':
            lines += [f'样片指纹：{record["sample_payload"]}', f'取样时间：{record["sampled_at"]}']
        elif kind == 'seal':
            lines += [f'封检印记：{record["seal_mark"]}', f'封存时间：{record["sealed_at"]}']
        else:
            lines += [f'复检结论：{record["verdict"]}', f'复检印记：{record["check_mark"]}',
                      f'复检时间：{record["rechecked_at"]}']
        lines.append(f'生成方式：本地模拟器 + 现装许可板放行（{now_stamp()}）')
        result_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')

        receipt = {
            'artifact_id': artifact_id,
            'title': title,
            'holder': ticket.holder,
            'order_id': order_id,
            'ticket_id': ticket.ticket_id,
            'grant': ticket.grant.to_dict(),
            'piece_id': ticket.piece_id,
            'record': record,
            'result_file': str(result_path),
            'issued_at': now_stamp(),
            'readable': False,
        }
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n',
                                encoding='utf-8')

        md_lines = [
            f'# 持单人回执 — {ticket.holder}',
            '',
            f'- 作业单：{order_id}',
            f'- 搭配：{ticket.service} / {ticket.zone} / {ticket.action}',
            f'- 结果：{title}，编号 {record["result_id"]}',
            f'- 可读结果文件：`{result_path.name}`',
            f'- 机器可读回执：`{receipt_path.name}`',
            '',
            '> 本回执由本地模拟工坊生成，不连接真实门禁或任何外部服务。',
        ]
        md_path.write_text('\n'.join(md_lines) + '\n', encoding='utf-8')

        # Read the result back exactly as the holder would.
        readback = result_path.read_text(encoding='utf-8')
        token = record['result_id']
        readback_ok = token in readback and ticket.holder in readback and result_path.exists()
        receipt['readable'] = readback_ok
        receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n',
                                encoding='utf-8')
        return Artifact(
            artifact_id=artifact_id,
            order_id=order_id,
            kind=kind,
            piece_id=ticket.piece_id,
            result_path=result_path,
            receipt_path=receipt_path,
            readback_ok=readback_ok,
            record=record,
        )
