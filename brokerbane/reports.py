"""Monthly progress reports: what was done for a person last month, and what still needs them.

Built from the journal (recorded events only) and the status buckets at the time the report is made. A report is
kept as it was produced; building the same month again returns the stored one. The email goes from the person's
own mailbox to the person's own address and nowhere else.
"""
from __future__ import annotations

import calendar
import time
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from .core import laws, outbound, storage
from .core import person as core_person
from .db import Database, dumps, loads
from .journal import Journal
from .monitoring import BUCKET_LABEL, BUCKETS, counts

DAY = 86400
SILENCE_DAYS = 14
REPLY_WORDS = {'done': 'they say deleted', 'no_record': 'they hold nothing', 'acknowledged': 'said "received"', 'answered': 'answered with an excuse',
               'refused': 'refused', 'form': 'want their form filled in', 'bounced': 'address is dead', 'id_wall': 'form demands ID',
               'not_applicable': 'only hold people elsewhere'}


def previous_period(now: float | None = None, tz: str = 'UTC') -> str:
    moment = datetime.fromtimestamp(now if now is not None else time.time(), ZoneInfo(tz))
    year, month = (moment.year, moment.month - 1) if moment.month > 1 else (moment.year - 1, 12)
    return f'{year:04d}-{month:02d}'


def period_bounds(period: str, tz: str = 'UTC') -> tuple[int, int]:
    year, month = (int(part) for part in period.split('-'))
    zone = ZoneInfo(tz)
    start = datetime(year, month, 1, tzinfo=zone)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=zone)
    return int(start.timestamp()), int(end.timestamp())


def complaints_ready(state: dict[str, Any], now: int) -> int:
    """Requests the core's "chase" would list a complaint route for, counted without writing anything."""
    total = 0
    for request in state.get('requests', {}).values():
        if not laws.REGULATOR.get(request.get('law'), (None,))[0]:
            continue
        waiting = request['state'] in ('sent', 'acknowledged', 'answered')
        if ('final_notice' in request.get('answers', []) and request.get('notice_due', 0) < now and request['state'] not in ('done', 'no_record')) \
                or (waiting and request.get('reminded') and request['reminded'] + SILENCE_DAYS * DAY < now) or request['state'] == 'id_wall':
            total += 1
    return total


class Reports:
    def __init__(self, db: Database, gateway: Any, journal: Journal | None = None):
        self.db = db
        self.gateway = gateway
        self.journal = journal or gateway.journal

    def list(self, person_id: str) -> list[dict[str, Any]]:
        rows = self.db.all('SELECT id, period, created_at, emailed_at, data FROM reports WHERE person_id = ? ORDER BY period DESC', (person_id,))
        return [{**row, 'data': loads(row['data'])} for row in rows]

    def get(self, person_id: str, period: str) -> dict[str, Any] | None:
        row = self.db.one('SELECT * FROM reports WHERE person_id = ? AND period = ?', (person_id, period))
        return {**row, 'data': loads(row['data'])} if row else None

    def build(self, person_id: str, period: str | None = None, *, tz: str = 'UTC', now: float | None = None) -> dict[str, Any]:
        """The report for `period` (default: last month). An existing one is returned as it was produced."""
        moment = int(now if now is not None else time.time())
        period = period or previous_period(moment, tz)
        existing = self.get(person_id, period)
        if existing:
            return existing
        found = self.gateway.people.require(person_id)
        start, end = period_bounds(period, tz)
        events = self.journal.events(person_id=person_id, since=start, until=end)
        state = self.gateway.state(person_id)
        sent = sum(1 for e in events if e['kind'] == 'sent')
        replies: dict[str, int] = {}
        for e in events:
            if e['kind'] == 'state' and e['to_state'] in REPLY_WORDS and e['from_state'] != 'draft':
                replies[e['to_state']] = replies.get(e['to_state'], 0) + 1
        buckets = counts(state, found.monitoring)
        data = {
            'period': period, 'person': found.display_name, 'sent': sent,
            'replies': [{'state': key, 'words': REPLY_WORDS[key], 'count': value} for key, value in sorted(replies.items())],
            'to_monitoring': replies.get('done', 0),
            'needs_you': buckets['needs_you'], 'complaints_ready': complaints_ready(state, moment),
            'buckets': [{'bucket': key, 'label': BUCKET_LABEL[key], 'count': buckets[key]} for key in BUCKETS],
            'letters_waiting': self.gateway.status(person_id)['letters_waiting'],
            'quiet': not events,
        }
        data['summary'] = summary(data)
        self.db.execute('INSERT OR IGNORE INTO reports (person_id, period, created_at, data) VALUES (?, ?, ?, ?)',
                        (person_id, period, moment, dumps(data)))
        return self.get(person_id, period)

    def email(self, person_id: str, period: str) -> bool:
        """Send the report to the person's own address, once. False when it is switched off, quiet with nothing
        needing them, already sent, or no mailbox password is stored."""
        report = self.get(person_id, period)
        found = self.gateway.people.require(person_id)
        # Whether a credential exists is the engine's question (an app password, Outlook sign-in, Bridge or a token), not the vault's.
        # The report goes from the person's mailbox to the person's own address, so it does not count against the caps meant for
        # letters to brokers; but it is automatic mail, so it waits while the provider has told us to slow down or Microsoft wants a fresh sign-in.
        if not report or report['emailed_at'] or not found.report_email or not self.gateway.can_send(person_id):
            return False
        if self.gateway.pacing.alerts(person_id):
            return False
        data = report['data']
        if data['quiet'] and not data['needs_you'] and not data['letters_waiting']:
            return False

        def send() -> bool:
            profile = core_person.need_profile(storage.load())
            item = {'to': profile['email'], 'subject': 'brokerbane: your report for ' + month_name(period), 'body': email_body(data)}
            outbound.smtp_send(profile, [item])
            return True
        sent = self.gateway.run(person_id, send, record=False)
        if sent:
            self.db.execute('UPDATE reports SET emailed_at = ? WHERE id = ?', (int(time.time()), report['id']))
        return sent


def month_name(period: str) -> str:
    year, month = (int(part) for part in period.split('-'))
    return calendar.month_name[month] + ' ' + str(year)


def summary(data: dict[str, Any]) -> str:
    if data['quiet']:
        needs = f" {data['needs_you']} brokers need you." if data['needs_you'] else ' Nothing needs you.'
        return 'Nothing changed this month.' + needs
    parts = [f"{data['sent']} letters sent"]
    parts += [f"{reply['count']} {reply['words']}" for reply in data['replies']]
    text = ', '.join(parts) + '.'
    if data['needs_you']:
        text += f" {data['needs_you']} brokers need you."
    if data['complaints_ready']:
        text += f" {data['complaints_ready']} complaints are ready to file."
    return text


def email_body(data: dict[str, Any]) -> str:
    lines = [f"Your brokerbane report for {month_name(data['period'])}, for {data['person']}.", '', data['summary'], '', 'Where every broker stands now:']
    lines += [f"  {item['label']}: {item['count']}" for item in data['buckets']]
    if data['letters_waiting']:
        lines += ['', f"{data['letters_waiting']} letters are waiting to be sent. Open the Outbox to send them."]
    lines += ['', 'A broker saying it deleted your data is a claim, not proof. brokerbane keeps asking on a cycle.',
              'This email went from your own mailbox to your own address. No broker received it.',
              'Generated ' + datetime.now(UTC).strftime('%Y-%m-%d') + '.']
    return '\n'.join(lines)
