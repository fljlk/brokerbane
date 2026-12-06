"""Where a broker holds people, and whether it can hold you: the regions on the broker list, and your choices about them.

A region is a place the letters already use (laws.PLACES: "eu", "uk", "california", ...) or "global". Nothing here is
guessed from a company's name: a region comes from the registry a company is listed in, the country domain of its own
website or privacy address, the evidence of a reviewed entry, or a reviewed correction with evidence.
"""

import re

from . import addresses, clock, errors, laws

GLOBAL = 'global'
US = ('california', 'us_other')
# The state registries this tool reads are US registries: a company on them sells data on US residents.
REGISTRIES = ('ca', 'or', 'tx', 'vt')
EEA = 'at be bg hr cy cz dk ee fi fr de gr hu ie it lv lt lu mt nl pl pt ro sk si es se no is li eu'.split()
# Country domains that say where a company works. Domains sold as generic names (.io, .ai, .co, .tv, .me, ...) are not
# here, so they add nothing; .co counts only as .com.co.
COUNTRY_DOMAINS = {**{tld: ('eu',) for tld in EEA}, 'uk': ('uk',), 'ch': ('switzerland',), 'ca': ('quebec', 'canada_other'), 'au': ('australia',),
                   'br': ('brazil',), 'mx': ('mexico',), 'za': ('south_africa',), 'jp': ('japan',), 'cl': ('chile',), 'ar': ('argentina',),
                   'com.co': ('colombia',), 'ec': ('ecuador',), 'pe': ('peru',), 'uy': ('uruguay',), 'il': ('israel',), 'in': ('india',), 'us': US}
FROM = {'registry': 'listed in a US state data broker registry', 'domain': 'a US state registry, and the country domain of its own website or address',
        'evidence': 'its reviewed entry, read on its own pages', 'reviewed': 'a reviewed correction, read on its own pages',
        'listed': 'a platform or a broker you added: everyone', 'unknown': 'not known, so everyone is written to'}
SHORT = {'eu': 'EU', 'uk': 'UK', 'us_other': 'US', 'california': 'California'}


def clean(places):
    """Only known places, sorted; "global" stands alone."""
    found = {str(p) for p in places or () if str(p) in laws.PLACES or str(p) == GLOBAL}
    return [GLOBAL] if GLOBAL in found else sorted(found)


def union(*lists):
    return clean(set().union(*[set(places or ()) for places in lists]))


def host(text):
    """The host name in a web address or after the @ of an email address, lower case, or ''."""
    found = re.search(r'(?:@|//|^)\s*(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)', str(text or '').strip().lower())
    return found.group(1) if found else ''


def domain_places(name):
    """The places a country domain names: ("eu",) for example.de, () for example.com or example.io."""
    labels = name.split('.')
    if len(labels) < 2:
        return ()
    return COUNTRY_DOMAINS.get('.'.join(labels[-2:])) or COUNTRY_DOMAINS.get(labels[-1], ())


def derive(key, broker, fixes=None):
    """The regions of one broker and where they come from: a reviewed correction with evidence, then the "only" of a
    reviewed entry, then what kind of entry it is. A registry company also holds the places of its own country domain."""
    fix = (fixes or {}).get(key) or {}
    if fix and addresses.web_address(fix.get('evidence')) and clean(fix.get('regions')):
        return clean(fix['regions']), 'reviewed'
    if clean(broker.get('only')):
        return clean(broker['only']), 'evidence'
    head = str(key).split('-')[0]
    if head in ('app', 'me'):
        return [GLOBAL], 'listed'
    if head in REGISTRIES:
        extra = set()
        for text in (broker.get('website'), addresses.email_domain(broker.get('email'))):
            extra.update(domain_places(host(text)))
        found = union(US, extra)
        return found, 'domain' if set(found) - set(US) else 'registry'
    return [GLOBAL], 'unknown'


def of(key, broker):
    """The regions stored on the entry, or derived now for a copy of the list made before regions existed."""
    if clean(broker.get('regions')) and broker.get('regions_from') in FROM:
        return clean(broker['regions']), broker['regions_from']
    return derive(key, broker)


def label(places):
    """A short name for a list of regions: "Everywhere", "US", "EU", "US, EU", ..."""
    places = set(clean(places))
    if GLOBAL in places:
        return 'Everywhere'
    words = []
    if set(US) <= places:
        words.append('US')
        places -= set(US)
    if {'quebec', 'canada_other'} <= places:
        words.append('Canada')
        places -= {'quebec', 'canada_other'}
    words += [SHORT.get(p) or laws.PLACES[p][0] for p in sorted(places)]
    return ', '.join(words) or 'Not known'


# The person's choices, kept in their state: {'all': bool, 'include': [keys], 'out': {key: {'ref': ..., 'at': ...}}}.
def choices(state):
    found = state.get('regions')
    return found if isinstance(found, dict) else {}


def marked_out(state, key):
    """What a broker answered when it said it holds only people elsewhere, or None."""
    broker = state.get('brokers', {}).get(key) or {}
    out = choices(state).get('out') or {}
    return next((out[k] for k in (key, broker.get('same_as')) if k and k in out), None)


def included(state, key):
    broker = state.get('brokers', {}).get(key) or {}
    return bool({key, broker.get('same_as')} & set(choices(state).get('include') or ()))


def relevant(state, key, broker=None):
    """Whether this broker can hold the person: included by them, or not marked out of region and holding everyone, the
    person's place, or anyone at all when they chose every region."""
    broker = broker if broker is not None else state.get('brokers', {}).get(key) or {}
    if included(state, key):
        return True
    if marked_out(state, key):
        return False
    if choices(state).get('all'):
        return True
    place = (state.get('profile') or {}).get('place')
    places = of(key, broker)[0]
    return GLOBAL in places or not place or place in places


def mark_out(state, key, ref):
    """The broker said it holds only people elsewhere: it is not written to again for this person, until they include it."""
    chosen = state.setdefault('regions', {})
    chosen.setdefault('out', {})[key] = {'ref': ref, 'at': clock.now()}
    chosen['include'] = [k for k in chosen.get('include', []) if k != key]


def sweep(state):
    """Set aside every first letter or form sheet never sent to a broker that cannot hold the person, as a skip does.
    Returns how many."""
    gone = [ref for ref, r in state.get('requests', {}).items()
            if r['state'] in ('draft', 'form') and not r.get('sent_at') and r['broker'] in state.get('brokers', {}) and not relevant(state, r['broker'])]
    for ref in gone:
        del state['requests'][ref]
    return len(gone)


def choose(state, key=None, include=None, every=None):
    """Include a broker outside your region (include=True), set it back (include=False), or switch every region on or off."""
    chosen = state.setdefault('regions', {})
    if every is not None:
        chosen['all'] = bool(every)
    if key is not None:
        if key not in state.get('brokers', {}):
            raise errors.Oops('No broker with the key ' + str(key) + '.')
        keep = set(chosen.get('include', []))
        if include:
            keep.add(key)
            (chosen.get('out') or {}).pop(key, None)
        else:
            keep.discard(key)
        chosen['include'] = sorted(keep)
    return {'every_region': bool(chosen.get('all')), 'included': sorted(chosen.get('include', [])), 'set_aside': sweep(state)}


def outside(state):
    """How many companies on the person's list cannot hold them (platforms and duplicates left out)."""
    return sum(1 for key, broker in state.get('brokers', {}).items() if not key.startswith('app-') and not broker.get('same_as') and not relevant(state, key, broker))
