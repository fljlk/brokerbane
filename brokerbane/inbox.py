"""Inbox tracking: reading broker replies from the person's mailbox, as little of it as possible.

What the person chooses (the setting `inbox:<person>`):
  on            read replies on a schedule (every 6 hours by default; the scheduled task is kept in step with this)
  folders       the only folders brokerbane opens, read-only: `brokerbane` by default, INBOX only when chosen
  plus          letters carry a Reply-To of `name+brokerbane@domain` (only where the provider's entry says it works)
  forward       track another mailbox instead, whose replies count as the person's: its address, servers, and a
                credential kept in the vault as `mail_forward:<person>` (it survives hands-off mode, which holds none of the sender's)

`guidance` writes, for the person's provider, the filter that moves broker replies into the folder: the `[req-` reference
every letter's subject carries, the sub-address when it is on, and the broker domains already written to.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from . import mailboxes
from .core import addresses
from .core.inbound import SHARED_MAIL
from .db import Database
from .errors import Problem

DEFAULT_FOLDER = 'brokerbane'
FOLDER_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9 ._/-]{0,98}$')
REFERENCE = '[req-'
SUB_ADDRESS_TAG = '+brokerbane'
FORWARD_KEY = 'mail_forward:'
LISTED_KINDS = ('forwarded', 'unconfirmed', 'stranger', 'delayed')
KEEP_LISTED = 50
CHUNK = 25  # broker domains per Gmail filter line: a filter's search box takes a limited length


def settings(db: Database, person_id: str) -> dict[str, Any]:
    saved = db.get_setting('inbox:' + person_id) or {}
    forward = saved.get('forward') or {}
    return {
        'on': bool(saved.get('on')), 'folders': [str(f) for f in saved.get('folders') or [DEFAULT_FOLDER]] or [DEFAULT_FOLDER],
        'plus': bool(saved.get('plus')), 'every_hours': int(saved.get('every_hours') or 6),
        'forward': {'enabled': bool(forward.get('enabled')), 'address': forward.get('address') or '', 'provider': forward.get('provider') or None,
                    'imap_host': forward.get('imap_host') or None, 'imap_port': forward.get('imap_port') or None,
                    'imap_security': forward.get('imap_security') or None},
    }


def forwarding(db: Database, person_id: str) -> dict[str, Any] | None:
    """The forwarding mailbox, when the person tracks one instead of their own."""
    found = settings(db, person_id)['forward']
    return found if found['enabled'] and found['address'] else None


def filter_guidance(provider_id: str | None, method: str, address: str, folder: str, plus: bool, domains: list[str], forward_to: str | None = None) -> dict[str, Any]:
    """The filter to create in the mail app, written for that provider's own screens."""
    provider = mailboxes.get(provider_id)
    name = provider['name'] if provider else 'your mail provider'
    sub = addresses.plus_address(address) if plus and address else None
    out: dict[str, Any] = {'applicable': True, 'provider': provider_id, 'provider_name': name, 'folder': folder, 'reference': REFERENCE, 'subaddress': sub,
                           'domains': domains, 'steps': [], 'lines': [], 'domain_lines': [], 'notes': [], 'forward_to': forward_to}
    if provider_id == 'tuta' or method == 'manual':
        out.update(applicable=False, notes=[f'{name} has no way for other programs to read mail, so brokerbane cannot read replies there. '
                                          'Either set a filter in Tuta that forwards broker replies to another mailbox and track that one (the forwarding option below), or paste each reply on its request page.'])
        return out
    act = f'forward it to {forward_to}' if forward_to else f'move it to a folder named {folder}'
    ids = [REFERENCE] + ([sub] if sub else [])
    domain_text = ', '.join(domains)
    out['notes'] += [f'Letters carry {REFERENCE}xxxxxxxx] in their subject, so a reply that keeps the subject is caught by that alone.']
    if sub:
        out['notes'].append(f'Replies to {sub} reach your mailbox like any other mail, so a filter on that address is exact.')
    if forward_to:
        out['notes'].append(f'Add {forward_to} as a forwarding address in your mail settings first: providers send it a confirmation code. '
                            'Automatic forwarding keeps the broker as the sender, which is what brokerbane needs. A reply you forward by hand comes from your own address, so it is only listed for you and changes nothing.')
        out['notes'].append('A mailbox used only for forwarded replies can be read in INBOX: choose INBOX under "Folders to read".')
    if provider_id == 'gmail':
        main = ' OR '.join([f'subject:"{REFERENCE}"'] + ([f'deliveredto:{sub}'] if sub else []))
        out['lines'] = [{'label': 'Gmail search line', 'text': main}]
        out['domain_lines'] = [{'label': f'Gmail search line for brokers {number * CHUNK + 1} to {number * CHUNK + len(group)}', 'text': 'from:(' + ' OR '.join(group) + ')'}
                               for number, group in enumerate(domains[i:i + CHUNK] for i in range(0, len(domains), CHUNK))]
        out['steps'] = ['In Gmail, open Settings (the gear), then See all settings, then Filters and Blocked Addresses, then Create a new filter.',
                        'Paste the search line below into the "Has the words" box and press Create filter.',
                        (f'Tick "Forward it to" and choose {forward_to}.' if forward_to else f'Tick "Apply the label", choose New label and name it {folder}. Gmail shows labels to other programs as folders.'),
                        'Tick "Never send it to Spam", then press Create filter.',
                        'To catch brokers that write without the reference, make one more filter for each broker-domain line below, with the same action.' if domains else None]
    elif provider_id == 'outlook':
        out['lines'] = [{'label': 'Subject includes', 'text': REFERENCE}] + ([{'label': 'Recipient address includes', 'text': SUB_ADDRESS_TAG + '@'}] if sub else [])
        out['steps'] = ['In Outlook.com, open Settings (the gear), then Mail, then Rules, then Add new rule.',
                        f'Name it brokerbane. Add the condition "Subject includes" and type {REFERENCE}',
                        (f'Add the action "Forward to" and choose {forward_to}.' if forward_to else f'Add the action "Move to" and choose New folder, named {folder}.'),
                        'Tick "Stop processing more rules" and press Save.',
                        f'Outlook rules take one condition each, so make a second rule with "Recipient address includes" {SUB_ADDRESS_TAG}@ for the sub-address.' if sub else None,
                        'For brokers that write without the reference, make another rule with "Sender address includes" and paste the broker domains below.' if domains else None]
    elif provider_id == 'icloud':
        out['lines'] = [{'label': 'Subject contains', 'text': REFERENCE}] + ([{'label': 'Recipient contains', 'text': SUB_ADDRESS_TAG + '@'}] if sub else [])
        out['steps'] = ['On icloud.com, open Mail, press the gear at the bottom of the sidebar and choose Rules.',
                        'Choose Add a Rule. Under "If a message", pick "Subject" and "contains", and type ' + REFERENCE,
                        ('Under "Then", pick "Forward to" and type ' + forward_to + '.' if forward_to else f'Under "Then", pick "Move to Folder" and choose {folder}. Create the folder first with the + in the Mail sidebar.'),
                        'Press Done. For brokers that write without the reference, add a rule for "Sender" "contains" each broker domain below.' if domains else 'Press Done.']
    elif provider_id == 'yahoo' or provider_id == 'aol':
        out['lines'] = [{'label': 'Subject contains', 'text': REFERENCE}] + ([{'label': 'Recipient contains', 'text': SUB_ADDRESS_TAG + '@'}] if sub else [])
        out['steps'] = [f'In {name}, open Settings, then More settings, then Filters, then Add new filters.',
                        f'Name it brokerbane. Under "Subject" choose "contains" and type {REFERENCE}',
                        (f'Yahoo cannot forward from a filter: set Forwarding to {forward_to} under Mailboxes instead, or move to a folder named {folder}.' if forward_to else f'Under "Choose folder" pick New folder and name it {folder}.'),
                        'Press Save. For brokers that write without the reference, add a filter with "Sender" "contains" each broker domain below.' if domains else 'Press Save.']
    elif provider_id == 'proton':
        sieve_if = ['header :contains "subject" "' + REFERENCE + '"'] + ([f'address :contains "to" "{SUB_ADDRESS_TAG}@"'] if sub else []) \
            + (['address :domain :is "from" [' + ', '.join(f'"{d}"' for d in domains) + ']'] if domains else [])
        if forward_to:
            script = 'require ["redirect"];\nif anyof (' + ', '.join(sieve_if) + ') {\n    redirect "' + forward_to + '";\n}'
        else:
            script = 'require ["fileinto"];\nif anyof (' + ', '.join(sieve_if) + ') {\n    fileinto "' + folder + '";\n}'
        out['lines'] = [{'label': 'Proton Sieve filter', 'text': script}]
        out['steps'] = ['In Proton Mail, open Settings, then Filters, then Add filter, then Add sieve filter (paid plans). On a free plan use Add filter with "Subject contains" and the text below instead.',
                        'Paste the Sieve filter below, name it brokerbane and save.',
                        f'Create the folder {folder} first under Settings, Folders and labels.' if not forward_to else None]
        out['notes'].append(f'Through Proton Bridge a folder is read as Folders/{folder}: write that in "Folders to read".')
    else:
        sieve = 'require ["fileinto"];\nif header :contains "subject" "' + REFERENCE + '" {\n    fileinto "' + folder + '";\n}'
        out['lines'] = [{'label': 'Subject contains', 'text': REFERENCE}] + ([{'label': 'Recipient contains', 'text': SUB_ADDRESS_TAG + '@'}] if sub else []) + [{'label': 'Sieve filter, for servers that take one', 'text': sieve}]
        out['steps'] = [f'In {name}\'s mail settings, find the filters or rules screen.',
                        f'Create a rule: when the subject contains {REFERENCE} , {act}.' + (f' Add a second rule for recipient {sub}.' if sub else ''),
                        f'Create the folder {folder} first if the rule needs one.' if not forward_to else None,
                        'For brokers that write without the reference, add a rule on the sender being one of the broker domains below.' if domains else None]
    out['steps'] = [step for step in out['steps'] if step]
    out['domain_text'] = domain_text
    out['ids'] = ids
    return out


class InboxTracking:
    def __init__(self, services: Any):
        self.s = services

    # settings
    def settings(self, person_id: str) -> dict[str, Any]:
        return settings(self.s.db, person_id)

    def save(self, person_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        current = self.settings(person_id)
        mailbox = self.s.gateway.mailbox_address(person_id)
        if 'folders' in payload:
            raw = payload['folders'] if isinstance(payload['folders'], list) else str(payload['folders']).split(',')
            names: list[str] = []
            for item in raw:
                name = str(item).strip()
                if not name:
                    continue
                name = 'INBOX' if name.upper() == 'INBOX' else name
                if name != 'INBOX' and not FOLDER_NAME.match(name):  # no control characters (a line break would be a second IMAP command)
                    raise Problem(f'"{name}" is not a folder name brokerbane can open. Use letters, digits, spaces and . _ - / (a Proton Bridge folder is Folders/brokerbane).')
                if name not in names:
                    names.append(name)
            if len(names) > 5:
                raise Problem('Read at most 5 folders.')
            current['folders'] = names or [DEFAULT_FOLDER]
        if 'every_hours' in payload and payload['every_hours'] not in (None, ''):
            try:
                hours = int(payload['every_hours'])
            except (TypeError, ValueError):
                raise Problem('Check every N hours takes a whole number of hours.') from None
            if not 1 <= hours <= 168:
                raise Problem('Check every N hours takes 1 to 168 hours.')
            current['every_hours'] = hours
        if 'plus' in payload:
            provider, _ = self.s.pacing.provider(person_id, mailbox)
            if payload['plus'] and not (provider and provider['plus_addressing']):
                raise Problem(f'{provider["name"] if provider else "This provider"} does not deliver an address with +brokerbane added to your own mailbox, so letters cannot carry one.')
            current['plus'] = bool(payload['plus'])
        if 'on' in payload:
            current['on'] = bool(payload['on'])
        if isinstance(payload.get('forward'), dict):
            current['forward'] = self._forward(current['forward'], payload['forward'], mailbox)
        saved = {**current, 'forward': {**current['forward']}}
        self.s.db.set_setting('inbox:' + person_id, saved)
        if payload.get('forward_password'):
            self.s.vault.set(FORWARD_KEY + person_id, str(payload['forward_password']).strip())
        if payload.get('remove_forward_password'):
            self.s.vault.set(FORWARD_KEY + person_id, None)
        self.s.tasks.sync_inbox_task(person_id, current['on'], current['every_hours'])
        return self.view(person_id)

    @staticmethod
    def _forward(old: dict[str, Any], new: dict[str, Any], mailbox: str) -> dict[str, Any]:
        out = dict(old)
        if 'enabled' in new:
            out['enabled'] = bool(new['enabled'])
        if 'address' in new:
            address = str(new['address'] or '').strip()
            if address and addresses.clean_email(address) != address.lower():
                raise Problem('That does not look like an email address.')
            out['address'] = address.lower()
        if out['enabled'] and not out['address']:
            raise Problem('Give the address of the mailbox that receives the forwarded replies.')
        if out['enabled'] and out['address'] == mailbox:
            raise Problem('The forwarding mailbox has to be a different one from the mailbox the letters are sent from.')
        if 'provider' in new:
            if new['provider'] and not mailboxes.get(new['provider']):
                raise Problem('Unknown provider.')
            out['provider'] = new['provider'] or None
        if new.get('imap_host'):
            host = mailboxes.valid_domain(str(new['imap_host']))
            if not host:
                raise Problem('That does not look like a server name.')
            out['imap_host'] = host
        elif 'imap_host' in new:
            out['imap_host'] = None
        if 'imap_port' in new:
            try:
                port = int(new['imap_port']) if new['imap_port'] not in (None, '') else None
            except (TypeError, ValueError):
                raise Problem('The reading port is a number.') from None
            if port is not None and not 0 < port < 65536:
                raise Problem('The reading port is a number between 1 and 65535.')
            out['imap_port'] = port
        if 'imap_security' in new:
            if new['imap_security'] not in (None, '', 'ssl', 'starttls'):
                raise Problem('Reading security is "ssl" or "starttls".')
            out['imap_security'] = new['imap_security'] or None
        return out

    # what was found
    def record(self, person_id: str, result: dict[str, Any], at: int | None = None) -> None:
        """Keep what a check turned up: how many replies it read, the folders it could not find, and the messages that
        changed nothing and are listed for the person (a reply forwarded by hand, mail that does not name the request...)."""
        moment = at if at is not None else self.s.pacing.now()
        replies = result.get('replies') or []
        last = {'at': moment, 'read': int(result.get('new_replies') or 0), 'missing': list(result.get('missing_folders') or []), 'folders': self.settings(person_id)['folders'],
                # the reply classifier's part: how many it read, where it and the rules disagreed, and what kept it from helping
                'by_model': sum(1 for item in replies if item.get('read_by') == 'model'),
                'disagreed': [{key: item.get(key) for key in ('ref', 'broker', 'kind', 'rules_kind')} for item in replies
                              if item.get('read_by') == 'model' and item.get('rules_kind') not in (None, 'unclear', item.get('kind'))],
                'classifier_problems': sorted({p for item in replies if (p := item.get('classifier_problem')) and not p.startswith('classifier unsure')})}
        self.s.db.set_setting('inboxlast:' + person_id, last)
        listed = self.listed(person_id)
        for item in replies:
            if item.get('kind') in LISTED_KINDS:
                ident = hashlib.sha256(f"{item.get('ref')}|{item.get('kind')}|{item.get('subject')}|{item.get('meaning')}|{moment}".encode()).hexdigest()[:10]
                listed.append({'id': ident, 'at': moment, **{key: item.get(key) for key in ('ref', 'broker', 'kind', 'subject', 'reads_as', 'meaning')}})
        self.s.db.set_setting('inboxlisted:' + person_id, listed[-KEEP_LISTED:] or None)

    def listed(self, person_id: str) -> list[dict[str, Any]]:
        return list(self.s.db.get_setting('inboxlisted:' + person_id) or [])

    def dismiss(self, person_id: str, item_id: str) -> list[dict[str, Any]]:
        kept = [item for item in self.listed(person_id) if item['id'] != item_id]
        self.s.db.set_setting('inboxlisted:' + person_id, kept or None)
        return kept

    # filter guidance
    def broker_domains(self, person_id: str) -> list[str]:
        """The domains brokerbane has written to (the sent requests' broker addresses), without free-mail providers."""
        state = self.s.gateway.state(person_id)
        found = {addresses.email_domain((state['brokers'].get(r['broker']) or {}).get('email')) for r in state['requests'].values() if r.get('sent_at')}
        return sorted(domain for domain in found if domain and domain not in SHARED_MAIL)

    def guidance(self, person_id: str) -> dict[str, Any]:
        found = self.settings(person_id)
        mailbox = self.s.gateway.mailbox_address(person_id)
        provider, method = self.s.pacing.provider(person_id, mailbox)
        folder = next((f for f in found['folders'] if f != 'INBOX'), DEFAULT_FOLDER)
        forward_to = found['forward']['address'] if found['forward']['enabled'] else None
        return filter_guidance(provider['id'] if provider else None, method, mailbox, folder, found['plus'], self.broker_domains(person_id), forward_to)

    def view(self, person_id: str) -> dict[str, Any]:
        found = self.settings(person_id)
        mailbox = self.s.gateway.mailbox_address(person_id)
        provider, method = self.s.pacing.provider(person_id, mailbox)
        task = next((t for t in self.s.tasks.list(person_id) if t['kind'] == 'check_inbox' and t['schedule']), None)
        reads_through_microsoft = method == 'oauth_microsoft' and not found['forward']['enabled']
        microsoft = self.s.gateway.mail_auth.status(person_id) if reads_through_microsoft else {}
        return {
            'settings': found, 'guidance': self.guidance(person_id), 'last': self.s.db.get_setting('inboxlast:' + person_id), 'listed': self.listed(person_id),
            'mailbox': {'address': mailbox, 'provider': provider['id'] if provider else None, 'provider_name': provider['name'] if provider else None, 'method': method,
                        'can_read': method != 'manual', 'plus_addressing': bool(provider and provider['plus_addressing'])},
            'forward_password_stored': self.s.vault.has(FORWARD_KEY + person_id),
            'microsoft_needs_reading': bool(reads_through_microsoft and microsoft.get('state') == 'connected' and not microsoft.get('inbox')),
            'task': {'id': task['id'], 'enabled': task['enabled'], 'next_run_at': task['next_run_at'], 'schedule_text': task['schedule_text'],
                     'last_run': task['last_run'] and {'status': task['last_run']['status'], 'summary': task['last_run']['summary'], 'started_at': task['last_run']['started_at']}} if task else None,
        }
