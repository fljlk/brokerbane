"""Sending limits: how many letters a mailbox may send, and when the next one may go.

Every letter goes to a brand-new recipient with near-identical text, which is what anti-spam systems look for, so each
mailbox (one per person, named by their sender address) has a cap per rolling 24 hours and per rolling 7 days. The cap
starts at the catalogue's figure for the provider (brokerbane/data/mail_providers.json, through `mailboxes.caps`), the
person may change it within a ceiling, and the figures are halved while it warms up and again after the provider pushed
back. Letters sent by hand count as much as letters sent from here: the provider cannot tell them apart.

    caps(person_id)            the figures in force, and why they are what they are
    save_limits(person_id, ..) the person's own caps, refused past the ceiling
    check(person_id, mailbox)  may an automatic letter go now, and if not, until when
    log_send(...)              one letter went out (automatic or by hand)
    throttle(...)              the provider said "slow down": stop for 48 hours, caps halved for 7 days
    pace(person_id)            everything the Outbox and the Overview show

The tables are `send_log` and `mailbox_state` (migration 2); the person's own caps are the setting `pacing:<person>`.
"""
from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from typing import Any

from . import mailboxes
from .db import Database
from .errors import Problem

DAY = 86400
WEEK = 7 * DAY
WARMUP_DAYS = 14
PAUSE_HOURS = 48
REDUCED_DAYS = 7
GAP = (180, 540)  # seconds between two automatic letters from one mailbox: 3 to 9 minutes, chosen at random
HORIZON_DAYS = 1500  # the finish date is not worked out beyond this


def halve(number: int) -> int:
    """Half, rounded up, and never less than one letter."""
    return max(1, math.ceil(number / 2))


class Pacing:
    def __init__(self, db: Database, gateway: Any, clock: Callable[[], float] = time.time, rng: random.Random | None = None):
        self.db = db
        self.gateway = gateway
        self.clock = clock
        self.rng = rng or random.Random()

    def now(self) -> int:
        return int(self.clock())

    # --- which mailbox, which provider -----------------------------------------------------------------------------
    def provider(self, person_id: str, mailbox: str) -> tuple[dict[str, Any] | None, str]:
        """The catalogue entry and sign-in method that apply to a person's mailbox (what they chose, else what the address says)."""
        mail = self.gateway.mail_settings(person_id)
        found = mailboxes.get(mail.get('provider')) or mailboxes.for_email(mailbox)
        return found, mailboxes.method_for(found, mail.get('method'))

    # --- the mailbox's state -----------------------------------------------------------------------------------------
    def state(self, person_id: str, mailbox: str) -> dict[str, Any]:
        return self.db.one('SELECT * FROM mailbox_state WHERE person_id = ? AND mailbox = ?', (person_id, mailbox)) or {
            'first_used_at': None, 'paused_until': None, 'reduced_until': None, 'pause_reason': None, 'next_send_at': None}

    def _update(self, person_id: str, mailbox: str, **fields: Any) -> None:
        self.db.execute('INSERT OR IGNORE INTO mailbox_state (person_id, mailbox) VALUES (?, ?)', (person_id, mailbox))
        sets = ', '.join(f'{name} = ?' for name in fields)
        self.db.execute(f'UPDATE mailbox_state SET {sets} WHERE person_id = ? AND mailbox = ?', (*fields.values(), person_id, mailbox))

    def own_limits(self, person_id: str) -> dict[str, int]:
        saved = self.db.get_setting('pacing:' + person_id) or {}
        return {key: int(saved[key]) for key in ('day', 'week') if saved.get(key)}

    # --- the caps ----------------------------------------------------------------------------------------------------
    def ceilings(self, provider: dict[str, Any] | None, method: str) -> dict[str, int]:
        """The most a person may raise each cap to: 10 percent of the published daily limit, or twice the default."""
        default = mailboxes.caps(provider['id'] if provider else None, method)
        day = mailboxes.daily_ceiling(provider['id'] if provider else None, method)
        return {'day': day, 'week': day * max(1, round(default['week'] / default['day']))}

    def figures(self, person_id: str, mailbox: str, at: int | None = None, first_used: int | None = None) -> dict[str, Any]:
        """The caps in force at a moment: the person's own (or the catalogue's), halved during warm-up and after a throttle."""
        moment = self.now() if at is None else at
        provider, method = self.provider(person_id, mailbox)
        default = mailboxes.caps(provider['id'] if provider else None, method)
        chosen = {**default, **self.own_limits(person_id)}
        state = self.state(person_id, mailbox)
        first = first_used if first_used is not None else state['first_used_at']
        warmup_ends = (first + WARMUP_DAYS * DAY) if first else None
        warm = warmup_ends is None or moment < warmup_ends  # before the first letter the warm-up has not started, and the first letter is held to it
        reduced = bool(state['reduced_until'] and moment < state['reduced_until'])
        effective = dict(chosen)
        for on in (warm, reduced):
            if on:
                effective = {key: halve(value) for key, value in effective.items()}
        return {'default': default, 'chosen': chosen, 'effective': effective, 'ceiling': self.ceilings(provider, method), 'warmup': warm,
                'warmup_ends_at': warmup_ends, 'reduced': reduced, 'reduced_until': state['reduced_until'] if reduced else None}

    def save_limits(self, person_id: str, mailbox: str, values: dict[str, Any], confirm: bool = False) -> dict[str, Any]:
        """Keep the person's own caps. Lower is always fine. Higher than the default needs `confirm`, and past the ceiling is refused."""
        provider, method = self.provider(person_id, mailbox)
        name = provider['name'] if provider else 'your provider'
        figures = self.figures(person_id, mailbox)
        saved = self.own_limits(person_id)
        if values.get('reset'):
            self.db.set_setting('pacing:' + person_id, None)
            return self.figures(person_id, mailbox)
        raising = False
        for key, word in (('day', 'a day'), ('week', 'a week')):
            if values.get(key) in (None, ''):
                continue
            try:
                number = int(values[key])
            except (TypeError, ValueError):
                raise Problem(f'The cap {word} must be a whole number.') from None
            if number < 1:
                raise Problem(f'The cap {word} must be at least 1.')
            top = figures['ceiling'][key]
            if number > top:
                raise Problem(f'{number} letters {word} is more than brokerbane allows for {name}: the ceiling is {top} {word} '
                              f'({"10 percent of what the provider publishes" if provider and provider.get("published_daily_limit") else "twice the default, because the provider publishes no limit"}). '
                              'Past that, mailboxes get blocked.')
            raising = raising or number > figures['default'][key]
            saved[key] = number
        if raising and not confirm:
            raise Problem(f'{name} may block your mailbox if it sends many near-identical letters to new addresses, even below its published limits. '
                          'Confirm that you want a higher cap than the default.', status=409)
        if saved.get('day') and saved.get('week') and saved['week'] < saved['day']:
            raise Problem('The cap a week cannot be lower than the cap a day.')
        self.db.set_setting('pacing:' + person_id, saved or None)
        return self.figures(person_id, mailbox)

    # --- the log -----------------------------------------------------------------------------------------------------
    def sent_since(self, person_id: str, mailbox: str, since: float) -> int:
        return int(self.db.scalar('SELECT COUNT(*) FROM send_log WHERE person_id = ? AND mailbox = ? AND at > ?', (person_id, mailbox, int(since))) or 0)

    def _times(self, person_id: str, mailbox: str, since: float) -> list[int]:
        return [row['at'] for row in self.db.all('SELECT at FROM send_log WHERE person_id = ? AND mailbox = ? AND at > ? ORDER BY at',
                                                 (person_id, mailbox, int(since)))]

    def log_send(self, person_id: str, mailbox: str, how: str, ref: str | None = None, at: int | None = None) -> None:
        """One letter went out. An automatic one also sets when the next automatic one may follow (3 to 9 minutes, at random)."""
        moment = self.now() if at is None else at
        self.db.execute('INSERT INTO send_log (person_id, mailbox, at, how, ref) VALUES (?, ?, ?, ?, ?)', (person_id, mailbox, moment, how, ref))
        fields: dict[str, Any] = {}
        if not self.state(person_id, mailbox)['first_used_at']:
            fields['first_used_at'] = moment
        if how == 'auto':
            fields['next_send_at'] = moment + self.rng.randint(*GAP)
        if fields:
            self._update(person_id, mailbox, **fields)

    def delay_next(self, person_id: str, mailbox: str, seconds: int, at: int | None = None) -> None:
        self._update(person_id, mailbox, next_send_at=(self.now() if at is None else at) + seconds)

    def throttle(self, person_id: str, mailbox: str, reason: str, at: int | None = None) -> None:
        """The provider pushed back: nothing automatic for 48 hours, caps halved for 7 days."""
        moment = self.now() if at is None else at
        self._update(person_id, mailbox, paused_until=moment + PAUSE_HOURS * 3600, reduced_until=moment + REDUCED_DAYS * DAY, pause_reason=str(reason)[:300])

    def lift_pause(self, person_id: str, mailbox: str) -> None:
        self._update(person_id, mailbox, paused_until=None, pause_reason=None)

    # --- may a letter go now? ----------------------------------------------------------------------------------------
    def counts(self, person_id: str, mailbox: str, at: int | None = None) -> dict[str, int]:
        moment = self.now() if at is None else at
        return {'day': self.sent_since(person_id, mailbox, moment - DAY), 'week': self.sent_since(person_id, mailbox, moment - WEEK)}

    def needs_sign_in(self, person_id: str, method: str) -> bool:
        return method == 'oauth_microsoft' and bool(self.gateway.mail_auth.needs_sign_in(person_id))

    def check(self, person_id: str, mailbox: str, at: int | None = None) -> dict[str, Any]:
        """Whether an automatic letter may go now: {'ok', 'reason', 'until', 'message'}. `reason` is one of sign_in, paused, day, week, gap."""
        moment = self.now() if at is None else at
        provider, method = self.provider(person_id, mailbox)
        name = provider['name'] if provider else 'your provider'
        if self.needs_sign_in(person_id, method):
            return {'ok': False, 'reason': 'sign_in', 'until': None, 'message': 'Sign in to Microsoft again in Settings: automatic sending for this mailbox is paused until you do.'}
        state = self.state(person_id, mailbox)
        if state['paused_until'] and moment < state['paused_until']:
            return {'ok': False, 'reason': 'paused', 'until': state['paused_until'], 'message': f'{name} pushed back, so automatic sending from this mailbox is paused.'}
        effective = self.figures(person_id, mailbox, moment)['effective']
        for key, window, words in (('day', DAY, 'today'), ('week', WEEK, 'this week')):
            times = self._times(person_id, mailbox, moment - window)
            if len(times) >= effective[key]:
                return {'ok': False, 'reason': key, 'until': times[len(times) - effective[key]] + window,
                        'message': f'{len(times)} letters have gone from this mailbox {words}, which is its cap of {effective[key]}.'}
        if state['next_send_at'] and moment < state['next_send_at']:
            return {'ok': False, 'reason': 'gap', 'until': state['next_send_at'], 'message': 'Letters are spaced 3 to 9 minutes apart.'}
        return {'ok': True, 'reason': None, 'until': None, 'message': ''}

    def over_cap(self, person_id: str, mailbox: str, extra: int = 1, at: int | None = None) -> str | None:
        """For letters the person sends by hand: the warning to confirm when `extra` more would pass a cap, else None."""
        moment = self.now() if at is None else at
        provider, _ = self.provider(person_id, mailbox)
        name = provider['name'] if provider else 'Your provider'
        effective, counts = self.figures(person_id, mailbox, moment)['effective'], self.counts(person_id, mailbox, moment)
        for key, words in (('day', 'today'), ('week', 'this week')):
            if counts[key] + extra > effective[key]:
                return (f'{name} may block your mailbox if you send more {words}. You have already sent {counts[key]} from it {words}, '
                        f'and the cap is {effective[key]}. Go on only if you accept that.')
        return None

    # --- when will the waiting letters have gone? --------------------------------------------------------------------
    def finish_at(self, person_id: str, mailbox: str, waiting: int, at: int | None = None) -> int | None:
        """The day the waiting letters will all have gone at the caps in force, worked out a day at a time over the
        rolling windows (including the warm-up ending and a throttle's halving wearing off). None when beyond about four years."""
        if waiting <= 0:
            return None
        moment = self.now() if at is None else at
        state = self.state(person_id, mailbox)
        t = max(moment, state['paused_until'] or 0)
        history = self._times(person_id, mailbox, moment - WEEK)
        first = state['first_used_at'] or t
        remaining, sims = waiting, []
        for _ in range(HORIZON_DAYS):
            effective = self.figures(person_id, mailbox, t, first_used=first)['effective']
            everything = history + sims
            day, week = sum(1 for a in everything if a > t - DAY), sum(1 for a in everything if a > t - WEEK)
            number = min(remaining, max(0, effective['day'] - day), max(0, effective['week'] - week))
            sims += [t] * number
            remaining -= number
            if remaining <= 0:
                return int(t)
            t += DAY
        return None

    # --- what the dashboard shows ------------------------------------------------------------------------------------
    def pace(self, person_id: str, at: int | None = None, waiting: int | None = None) -> dict[str, Any]:
        moment = self.now() if at is None else at
        mailbox = self.gateway.mailbox_address(person_id)
        provider, method = self.provider(person_id, mailbox)
        figures = self.figures(person_id, mailbox, moment)
        counts = self.counts(person_id, mailbox, moment)
        state = self.state(person_id, mailbox)
        waiting = len(self.gateway.outbox(person_id)) if waiting is None else waiting
        verdict = self.check(person_id, mailbox, moment)
        paused = bool(state['paused_until'] and moment < state['paused_until'])
        effective = figures['effective']
        return {
            'mailbox': mailbox, 'provider': provider['id'] if provider else None, 'provider_name': provider['name'] if provider else 'Your provider',
            'method': method, 'by_hand': method == 'manual', 'plus_addressing': bool(provider and provider['plus_addressing']),
            'sent_day': counts['day'], 'sent_week': counts['week'], 'cap_day': effective['day'], 'cap_week': effective['week'],
            'left_day': max(0, effective['day'] - counts['day']), 'left_week': max(0, effective['week'] - counts['week']),
            'over_cap': counts['day'] >= effective['day'] or counts['week'] >= effective['week'],
            'default': figures['default'], 'chosen': figures['chosen'], 'ceiling': figures['ceiling'], 'own': self.own_limits(person_id),
            'warmup': figures['warmup'], 'warmup_ends_at': figures['warmup_ends_at'], 'reduced': figures['reduced'], 'reduced_until': figures['reduced_until'],
            'paused': paused, 'paused_until': state['paused_until'] if paused else None, 'pause_reason': state['pause_reason'] if paused else None,
            'sign_in_again': verdict['reason'] == 'sign_in', 'next_send_at': state['next_send_at'] if state['next_send_at'] and state['next_send_at'] > moment else None,
            'blocked': {'reason': verdict['reason'], 'until': verdict['until'], 'message': verdict['message']} if not verdict['ok'] else None,
            'waiting': waiting, 'finish_at': self.finish_at(person_id, mailbox, waiting, moment),
            'unblock': (provider or {}).get('unblock'), 'alerts': self.alerts(person_id, mailbox, moment),
        }

    # --- Needs-you items at the mailbox level --------------------------------------------------------------------------
    def alerts(self, person_id: str, mailbox: str | None = None, at: int | None = None) -> list[dict[str, Any]]:
        """Things only the person can fix about their mailbox, shown beside the requests that need them: the provider pushed
        back (with its unblock page), or Microsoft needs a fresh sign-in."""
        moment = self.now() if at is None else at
        mailbox = self.gateway.mailbox_address(person_id) if mailbox is None else mailbox
        provider, method = self.provider(person_id, mailbox)
        name = provider['name'] if provider else 'Your provider'
        found: list[dict[str, Any]] = []
        if self.needs_sign_in(person_id, method):
            found.append({'kind': 'sign_in_again', 'title': 'Sign in to Microsoft again',
                          'body': 'Microsoft stopped accepting the saved sign-in for this mailbox, so no letter goes out from here until you sign in again.',
                          'link': {'label': 'Sign in again in Settings', 'url': f'#/p/{person_id}/settings/mailbox'}, 'until': None})
        state = self.state(person_id, mailbox)
        if state['paused_until'] and moment < state['paused_until']:
            page = (provider or {}).get('unblock')
            body = (f'{name} refused a letter in a way that means "slow down" ({state["pause_reason"] or "no reason given"}). That letter is still in the Outbox. '
                    f'Automatic sending from this mailbox is paused until the time shown and the caps are halved for a week. ')
            body += (f'{page["label"]} explains how to get a blocked mailbox sending again.' if page else f'{name} publishes no page for this; its support can say whether the mailbox is blocked.')
            found.append({'kind': 'throttled', 'title': f'{name} pushed back on your mailbox', 'body': body, 'link': page and {'label': page['label'], 'url': page['url']},
                          'until': state['paused_until']})
        return found
