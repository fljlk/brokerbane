"""Your copy of the broker list: who is on it, who you skip, and what changed since your copy was made."""

import json
import secrets
from contextvars import ContextVar

from . import addresses, errors, laws, person, records, regions, registry, templates

# brokerbane: the service keeps one list for the whole instance. While it runs an operation it sets this to a function
# that refreshes that list and returns (found, gone, where); load_brokers then takes it into this person's copy. Unset
# (the core's own command line), the list is built and kept per person as upstream does.
shared = ContextVar('brokerbane_shared_list', default=None)


def import_registry(state, text=None):
    """With text: read one California registry file (used by the tests). Without: fetch every source."""
    if text is None:
        return load_brokers(state)
    found = registry.read_registry(text)
    if len(found) < 20:
        raise errors.Oops('The registry returned almost nothing, so nothing was imported.')
    return take(state, found)


def take(state, found):
    added = sum(1 for key in found if key not in state['brokers'])
    for key, broker in found.items():
        state['brokers'][key] = {**state['brokers'].get(key, {}), **broker}
    # A company the list now reaches only through its own page gets each first letter still waiting for it as a form sheet,
    # so no letter is left addressed to nobody.
    for request in state['requests'].values():
        broker = found.get(request['broker'])
        if broker and not broker['email'] and addresses.form_url(broker) and request['state'] == 'draft' and request.get('via') != 'form':
            request.pop('draft', None)
            request.update(via='form', subject=laws.LAW_NAME[request['law']] + ' [' + request['ref'] + ']', body=templates.form_text(person.need_profile(state), request['law'], request['ref']))
            records.log(request, 'The list now gives only their form: written as a form sheet.')
    return {'in_registry': len(found), 'new': added, 'with_email': sum(1 for b in found.values() if b['email'])}


def load_brokers(state):
    """Get the broker list: live from every registry, with the copy shipped with this tool standing in for any
    registry that cannot be reached."""
    if shared.get() is not None:
        found, gone, where = shared.get()()
    else:
        shipped = json.loads(registry.BUNDLED_LIST.read_text(encoding='utf-8')) if registry.BUNDLED_LIST.exists() else {}
        data, problems = registry.gather(shipped, conditional=False)
        found = registry.usable(data['brokers'])
        if not found:
            raise errors.Oops('Could not reach any registry and there is no bundled list. Check your connection and try again.')
        live = [source for source in registry.SOURCES if source['url']]
        where = 'the live registry and the list shipped with this tool' if len(problems) < len(live) else 'the list shipped with this tool'
        gone = {key: broker.get('same_as', '') for key, broker in data['brokers'].items() if broker.get('same_as')}
        gone.update({key: '' for key in registry.corrections().get('left_out', {}) if key not in gone})
    taken = take(state, found)
    return {**taken, 'dropped': forget(state, gone), 'from': where}


def forget(state, gone):
    """A company found to be one already listed, or left out on purpose, after your copy of the list was made leaves
    your copy too, so it is not written to twice. A letter for it not yet sent is thrown away. One that already went out
    keeps the broker's record, for its replies, and marks the company it is one with as asked."""
    dropped = 0
    for key, same in sorted(gone.items()):
        if key not in state['brokers']:
            continue
        for ref in [ref for ref, r in state['requests'].items() if r['broker'] == key and r['state'] == 'draft' and not r['sent_at']]:
            del state['requests'][ref]
        if any(r['broker'] == key for r in state['requests'].values()):
            if same:
                state['brokers'][key]['same_as'] = same
        else:
            del state['brokers'][key]
            dropped += 1
    return dropped


def add_broker(state, name, email, website=''):
    name, email = ' '.join(str(name).split()), addresses.clean_email(email)
    if not name or not email:
        raise errors.Oops('A broker needs a name and a privacy email address.')
    key = 'me-' + secrets.token_hex(4)
    state['brokers'][key] = {'name': name, 'email': email, 'website': str(website).strip(), 'rights_url': '', 'source': 'added by you'}
    return key


def apps(state, text=''):
    """Social media, shops and big tech. Nothing is ever written to one of these unless you name it: letters --match NAME.
    That letter leaves your account alone. With --everything it asks for all of it, account included; download your data first."""
    return [{'name': b['name'], 'letter': 'letters --match "' + b['name'] + '"' if b.get('email') else 'they publish no privacy email; use their page', 'their_privacy_page': addresses.form_url(b),
             'download_your_data_first': b.get('export_url', ''), 'close_your_account_yourself': b.get('delete_url', '')}
            for key, b in sorted(state['brokers'].items(), key=lambda item: item[1]['name'].lower()) if key.startswith('app-') and str(text).strip().lower() in b['name'].lower()]


def find_brokers(state, text='', limit=50):
    """Look through the list by name, so you can see who is on it before you write to anyone."""
    skipped, want = set(state.get('skip', [])), str(text).strip().lower()
    went = lambda r: r['state'] != 'draft' or bool(r['sent_at'])
    # A first letter or form sheet only written still waits on your send or forms page. Sorted, so that a request that
    # went out has the last word for its broker.
    asked = {r['broker']: 'already asked' if went(r) else 'form sheet written, not submitted' if r.get('via') == 'form' else 'letter written, not sent'
             for r in sorted(state['requests'].values(), key=went)}
    found = [{'name': b['name'], 'email': b.get('email', ''), 'website': b.get('website', ''), 'from': b.get('source', ''), 'holds_people_in': regions.label(regions.of(key, b)[0]),
              'status': 'skipped by you' if key in skipped else asked.get(key, 'not asked yet' if regions.relevant(state, key, b) else 'outside where you live, not written to')}
             for key, b in sorted(state['brokers'].items(), key=lambda item: item[1]['name'].lower()) if want in b['name'].lower()]
    return {'matching': len(found), 'brokers': found[:limit]}


def skip_brokers(state, text, undo=False):
    """Leave brokers out. You decide who gets a letter: a broker you skip is never written to, and a letter
    already written for it but not yet sent is thrown away. Given a request's reference instead: a first letter not yet
    sent leaves that one broker out the same way; after that, it sets aside only the answer, reminder or notice written
    for that request and not yet sent, and does not count it as sent. REF:LABEL sets aside one of several."""
    want = str(text).strip().lower()
    ref, label = want.partition(':')[::2]
    request = state['requests'].get(ref)
    if request and (label or request['state'] != 'draft' or request['sent_at']):
        return {'set_aside': records.clear_mail(state, records.follow_up(state, ref, label, 'skip'), sent=False)}
    if not want:
        raise errors.Oops('Say which brokers: a word from their name.')
    keys = [request['broker']] if request else [key for key, b in state['brokers'].items() if want in b['name'].lower()]
    skipped = set(state.get('skip', []))
    skipped = skipped - set(keys) if undo else skipped | set(keys)
    state['skip'] = sorted(skipped)
    if not undo:
        for ref in [ref for ref, r in state['requests'].items() if r['broker'] in keys and r['state'] == 'draft' and not r['sent_at']]:
            del state['requests'][ref]
        records.clear_mail(state, lambda item: item['ref'] in state['requests'] and state['requests'][item['ref']]['broker'] in keys, sent=False)
    return {'brokers': sorted(state['brokers'][key]['name'] for key in keys), 'skipped_now': not undo}
