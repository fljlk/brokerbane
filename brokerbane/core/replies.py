"""Reading what a broker wrote back: what the excuse means, and what to answer."""

import json
import re

from . import addresses, clock, context, errors, formcheck, laws, outbound, person, records, regions, storage, templates

# "We hold data only on US residents", "the CCPA applies to California residents only": said to someone living elsewhere,
# there is nothing of theirs to delete. Each pattern needs a US place and a word that excludes everyone else, so a footer
# telling Californians where to complain is not enough; and it is checked after "done", so a deletion stays a deletion.
US_PLACE = (r'(?:u\.\s?s\.(?:\s?a\.)?|usa\b|united states(?: of america)?|american|californian?|vermont|texas|oregon'
            r'|us(?= (?:residents?|consumers?|citizens?|individuals?|persons?|people|households?)\b))')
US_PEOPLE = r'(?:\s+(?:residents?|consumers?|citizens?|individuals?|persons?|people|households?|data subjects?))?'
RESIDENTS_OF = r'(?:residents of\s+(?:the\s+)?(?:state of\s+)?)?'
OUT_OF_REGION = '|'.join([
    # "we only maintain information about U.S. residents", "our services are only available to residents of the United States"
    r'\b(?:only|solely|exclusively)\b[^.!?]{0,80}?\b(?:on|about|of|from|for|regarding|relating to|related to|concerning|to|in|within)\s+(?:the\s+)?' + RESIDENTS_OF + US_PLACE + US_PEOPLE + r'(?!\w)',
    r'\blimited to\s+(?:the\s+)?' + RESIDENTS_OF + US_PLACE + r'(?!\w)',
    # "only applies to residents of certain US states"
    r'\b(?:only|solely|exclusively|limited to)\b[^.!?]{0,80}?\b(?:certain|some|specific|select(?:ed)?|particular|applicable)\s+(?:u\.\s?s\.|us|united states)\s+states\b',
    # "U.S. residents only", "residents of California only"
    r'(?<!\w)' + US_PLACE + r'\s+(?:residents?|consumers?|citizens?|individuals?)\s+only\b|\bresidents of\s+(?:the\s+)?(?:state of\s+)?' + US_PLACE + r'\s+only\b',
    # "the CCPA applies to California residents"
    r'\b(?:ccpa|cpra|california consumer privacy act|california privacy rights act)\b[^.!?]{0,80}?\bappl(?:y|ies|icable)\b[^.!?]{0,30}?\b(?:to|for)\s+' + RESIDENTS_OF + r'californian?s?\b',
    # "we do not collect data on individuals outside the United States", "as you reside outside the U.S."
    r"\b(?:do not|does not|don't|doesn't|cannot|can't|no longer)\s+(?:collect|hold|have|maintain|process|sell|store|keep|operate|offer|do business|provide)\b[^.!?]{0,80}?\boutside (?:of\s+)?(?:the\s+)?" + US_PLACE + r'(?!\w)',
    r'\b(?:reside|resides|resident|residing|live|lives|living|located|based)\s+outside (?:of\s+)?(?:the\s+)?' + US_PLACE + r'(?!\w)',
    # "you are not a California resident", "non-US residents"
    r'\b(?:not|non)[- ](?:an?\s+)?' + US_PLACE + r'\s+residents?\b|\bnot (?:an?\s+)?residents? of\s+(?:the\s+)?(?:state of\s+)?' + US_PLACE + r'(?!\w)',
])

# What a broker's reply usually means. Checked in this order; the first match wins.
REPLY_RULES = [
    ('bounced', r'\b(?:undeliverable|delivery (?:status notification|has failed|failed|incomplete)|could ?n[o\']t be delivered|address (?:not found|couldn\'?t be found)|mailbox (?:unavailable|not found|is full)|user unknown|no such (?:user|recipient|address)|recipient address rejected|mailer-daemon)\b'),
    ('done', r'\b(?:has|have) (?:now |since |already )?been (?:deleted|removed|erased|suppressed|opted out|processed|completed)\b|\b(?:we have|we\'ve) (?:now |since |already )?(?:deleted|removed|erased|suppressed|completed|processed|opted you out)\b|\bwe (?:deleted|removed|erased|suppressed)\b|\b(?:was|were) (?:deleted|removed|erased|suppressed)\b|\bsuccessfully (?:deleted|removed|opted|processed)\b|\brequest (?:is|has been) complete'),
    ('out_of_region', OUT_OF_REGION),
    ('click_link', r'\b(?:click|follow|open|use) (?:on )?(?:the|this) (?:link|button)\b|\bverification (?:link|code)\b|\b(?:verify|confirm) your e-?mail\b|\b(?:verify|confirm)\b[^.!?]{0,60}\b(?:link|button)\b'),
    ('wants_id', r'\b(?:government[- ]issued|photo id|driver\'?s licen[cs]e|passport|identity document|proof of identity|copy of (?:your )?id|notari[sz]ed|power of attorney)\b'),
    ('wants_details', r'\b(?:additional|more|further) (?:information|details|identifiers)\b|\b(?:insufficient|not (?:have )?(?:sufficient|enough)|(?:do|does) not have (?:sufficient|enough)) information\b|\bplease (?:provide|reply with|send)\b[^.!?]{0,80}\b(?:date of birth|address|phone|full name)\b'),
    ('no_record', r'\b(?:found no|did not (?:locate|find)|(?:were|are) unable to (?:locate|find)|could not (?:find|locate)|no records? (?:matching|found|were found|was found))\b[^.!?]{0,120}\b(?:records?|information|data|match)|\b(?:have|has|hold|holds) no (?:personal )?(?:records?|data|information)\b|\b(?:provided|returned|produced) no (?:results|matches)\b|\bnot (?:found|located) in our (?:systems?|records|databases?|files)\b|\bnothing (?:matched|was found)\b|\b(?:do|does) not (?:have|hold) (?:any )?(?:records?|data|(?:personal )?information)\b[^.!?]{0,60}\b(?:about|on|for|matching|associated)\b'),
    ('moved', r'\b(?:instead|no longer (?:monitored|used|in use|active)|not monitored|new (?:e-?mail )?address|(?:send|direct|forward|submit|resubmit) (?:your|this|the|all|any|such)\b[^.!?]{0,60}\bto)\b[^!?]{0,260}?[\w.+-]+@[\w-]+\.\w'),
    ('use_form', r'\b(?:web ?form|online form|our form|privacy (?:portal|center|request page)|opt[- ]?out (?:form|page|portal)|submit (?:your|the|a) request (?:through|via|using|at|on)|complete (?:the|our) (?:form|portal)|(?:do|does) not (?:accept|process)[^.!?]{0,60}(?:by|via|through|over) e-?mail|(?:sent|submitted|received) (?:by|via|through) e-?mail (?:are|is) not (?:processed|accepted)|not intended for privacy[- ]related requests|not monitored)\b|\b(?:this|the|our) (?:e-?mail address|address|inbox|mailbox)\b[^.!?]{0,40}\b(?:does not|cannot|will not) (?:accept|process|take)\b|\b(?:please|you (?:must|need to|will need to|have to))\b[^.!?]{0,80}\b(?:use|complete|submit|fill (?:in|out))\b[^.!?]{0,60}\b(?<!contact )(?:form|portal|privacy (?:choices|cent(?:er|re)))\b|\b(?:to|can|may) (?:opt[- ]?out|submit (?:a|your) request|exercise your (?:privacy )?rights)\b[^.!?]{0,80}\b(?:visit|go to|use|using)\b|\bplease visit\b[^.!?]{0,80}\b(?:opt[- ]?out|privacy|request)'),
    ('refused', r'\b(?:unable to (?:process|verify|honou?r|complete|fulfil)|cannot (?:process|verify|honou?r|complete|fulfil)|can\'?t (?:process|verify)|(?:is|has been|are) (?:denied|declined|rejected)|we (?:deny|decline)|not (?:subject to|covered by|applicable)|does not apply|exempt|(?:only|solely) (?:to|for) residents|will not be (?:taking action|acting) on)\b|\b(?:have|has) not (?:been )?(?:deleted|removed|erased|processed)\b|\bcannot be (?:deleted|removed|erased|processed|completed|honou?red)\b'),
    ('received', r'\b(?:received|receipt of|acknowledge|thank you for (?:contacting|your)|ticket|case (?:number|id)|(?:will|\'ll) (?:respond|review|process|get back|delete|remove|erase)|will be (?:deleted|removed|erased|suppressed|processed|completed)|(?:aim|try|strive) to (?:respond|reply|get back)|request has been (?:successfully )?(?:submitted|logged|created))\b'
                 r'|\b(?:not (?:been )?(?:completed|processed|finished) yet|(?:stays?|remains?) open|on file|in progress|pending|under review|being (?:processed|reviewed)|will (?:email|contact|notify|update) you|will be in touch)\b'),
]

MEANING = {
    'done': 'They say it is done. A broker saying so is a claim, not proof, but it is the answer you wanted.',
    'no_record': 'They say they hold nothing on you. Fine. One down.',
    'out_of_region': 'They say they hold data only on people in the US (or one US state), so nothing on someone living where you do. The request is closed as not applicable, '
                     'and this broker is no longer written to or chased for you. If you know they hold your data, include them again on the Brokers screen (or run "regions include NAME").',
    'click_link': 'They want you to click a link to confirm. This tool never clicks links for you. Look at where the link goes: if it is on the broker\'s own website, click it yourself. If it goes anywhere else, ignore it. Decide soon: these links expire, some within the hour, and a request nobody confirms is usually cancelled.',
    'wants_id': 'They want your ID. A company that sells personal data wants more personal data. No.',
    'use_form': 'They want you to use their web form. You already asked in writing; they just prefer a form with a CAPTCHA.',
    'wants_details': 'They want more details about you before they will delete the details they have about you.',
    'refused': 'They refused. Answer once; if they refuse again, send the final notice.',
    'received': 'An automatic "we got it". Means nothing yet. The clock keeps running.',
    'bounced': 'Your letter bounced: that address is dead and nothing reached them. Look on their own website for a privacy address or a form.',
    'moved': 'They want the request sent to a different address. I only believe an address on the broker\'s own domain; check any other one on their website before you use it.',
    'unclear': 'I cannot tell what this means. Read it yourself; if they ask for a link click or an ID, do not.',
}


# Words that mention something without saying it happened or is wanted. Each runs to the next comma or the end of the
# sentence, and is removed before the rules named for it are checked.
# "You do not need to fill in the opt-out form" is not a demand to use the form (checked for every rule).
NOT_NEEDED = r'\b(?:(?:do|does|did) not|don\'?t|doesn\'?t|no) need to\b[^.!?;]*'
# "We will write once all actions have been completed" is not done; "after review, it has been deleted" still is.
NOT_YET = r'\b(?:once|when|after|until|as soon as|if)\b[^,.!?;]*'
# "We will be in touch if we need any additional information" is not a request for more details,
# and nor is "if you require further details ... please visit our privacy policy": that offers details and points to a page.
IF_WE_NEED = r'\bif (?:we|they|our team) (?:need|require)s?\b[^,.!?;]*|\b(?:if you (?:need|require|want)|for) (?:any )?(?:additional|more|further) (?:information|details)\b[^.!?;]*?\b(?:see|visit|refer|consult|click|go to)\b'
# "We have processed your request and were unable to find any data" is not a deletion: nothing was held.
NOTHING_FOUND = r'\b(?:processed|completed?)\b(?:(?!delet|remov|eras|suppress)[^!?]){0,80}?\b(?:(?:unable to|did not|could not|cannot) (?:find|locate)|found no)\b'
# "It has not been processed yet" and "we need an additional 45 days" are not refusals: a sentence that says the
# request is still open is set aside, and so is "if we are unable to verify it, we will write".
STILL_OPEN_WORDS = r'\b(?:yet|pending|in progress|under review|being (?:processed|reviewed)|additional (?:time|\d+ (?:calendar |business )?days))\b'
STILL_OPEN = r'[^.!?;]*' + STILL_OPEN_WORDS + r'[^.!?;]*'
# "Your request has been processed and your record will be removed within 30 days" is a promise, not a deletion:
# nothing is gone yet, so the request stays open and is chased like any other.
PROMISED = r'\b(?:processed|completed?)\b(?:(?!delet|remov|eras|suppress)[^!?]){0,120}?\b(?:if (?:present|found|it exists)|will be (?:deleted|removed|erased|suppressed)|within \d+ (?:business |calendar |working )?days)\b'
# An out-of-office note says "unable to respond" or "cannot process email" about the sender's week, not about the request.
AUTOMATIC = r'(?:(?:re|fwd?|aw|tr) ?: ?)*(?:auto(?:matic)?[- ]?(?:reply|response)|out of (?:the )?office) ?:'
SET_ASIDE = {'done': NOT_YET + '|' + NOTHING_FOUND + '|' + PROMISED, 'wants_details': IF_WE_NEED, 'refused': NOT_YET + '|' + STILL_OPEN}


def set_aside(kind, flat):
    """The reply without the words set aside for a rule. For "refused" it gives exactly what
    re.sub(SET_ASIDE['refused'], ' ', flat) gives, in time that grows with the length of the reply and not with its
    square: that pattern looks ahead to the end of the sentence from every letter, so a long reply with no full stops
    (a table, a footer, a pasted log) held up everything behind it. Here each sentence is asked once where its last
    still-open word is; before that word the pattern always matches where it stands, and after it only a "once ..."
    clause can."""
    if kind != 'refused':
        return re.sub(SET_ASIDE[kind], ' ', flat)
    either, not_yet, out = re.compile(SET_ASIDE['refused']), re.compile(NOT_YET), []
    for piece in re.split(r'([.!?;])', flat):
        last, at = max((found.start() for found in re.finditer(STILL_OPEN_WORDS, piece)), default=-1), 0
        while True:
            found = (either if at <= last else not_yet).search(piece, at)
            if not found:
                break
            out += [piece[at:found.start()], ' ']
            at = found.end()
        out.append(piece[at:])
    return ''.join(out)


# The tool rewrites its own rules. A reply it cannot read costs you one line: a few words from it and what they meant.
# From then on it reads that reply by itself. learned.json holds the rules people sent in, so everyone's copy gets smarter.
LEARNED = json.loads((storage.DATA / 'learned.json').read_text(encoding='utf-8')) if (storage.DATA / 'learned.json').exists() else []


def teach(state, kind, phrase):
    phrase = ' '.join(str(phrase).lower().split())
    if kind not in MEANING or kind == 'unclear':
        raise errors.Oops('What it meant must be one of: ' + ', '.join(k for k in MEANING if k != 'unclear') + '.')
    if not 2 <= len(phrase.split()) <= 12:
        raise errors.Oops('Give 2 to 12 words from the reply; that was ' + str(len(phrase.split())) + '. A short piece that carries the meaning is enough.')
    if re.search(r'[\d@/]', phrase):
        raise errors.Oops('Leave out numbers, addresses and links: a rule is meant to be shared, so it carries nothing about anyone.')
    state['learned'] = [rule for rule in state.get('learned', []) if rule[1] != phrase] + [[kind, phrase]]
    return {'rules_you_taught': len(state['learned']), 'share': share(state)}


def share(state):  # what you taught it, with nothing about you in it; post it as an issue and every copy learns it
    return [kind + ': ' + phrase for kind, phrase in state.get('learned', [])]


def classify(text, learned=()):
    return taught_kind(text, learned) or rule_kind(text)


def _flat(text):
    return re.sub(NOT_NEEDED, ' ', ' '.join(str(text).lower().split()))


def taught_kind(text, learned=()):
    """The kind a taught phrase gives the reply (the person's, then the shipped ones), or None."""
    flat = _flat(text)
    return next((kind for kind, phrase in list(learned) + LEARNED if kind in MEANING and phrase in flat), None)


def rule_kind(text):
    flat = _flat(text)
    for kind, pattern in REPLY_RULES:
        if re.search(pattern, set_aside(kind, flat) if kind in SET_ASIDE else flat):
            return 'received' if kind == 'refused' and re.match(AUTOMATIC, flat) else kind  # an automatic reply refuses nothing
    return 'unclear'


def read_kind(text, learned=(), profile=None):
    """The kind of a reply and who read it: (kind, by, rules' kind, classifier problem). A taught phrase decides first,
    then the rules. A reply classifier the service linked (context.classifier()) reads the replies the rules call
    unclear, or every reply first when the person chose "model first"; it only ever names a kind, and when it gives none
    (off, down, unsure) the rules' answer stands."""
    found = taught_kind(text, learned)
    if found:
        return found, 'taught', None, None
    rules = rule_kind(text)
    model = context.classifier()
    if model is None or (rules != 'unclear' and getattr(model, 'mode', 'fill_gaps') != 'model_first'):
        return rules, 'rules', rules, None
    answer = model(text, profile) or {}
    if answer.get('kind') in MEANING and answer['kind'] != 'unclear':
        return answer['kind'], 'model', rules, None
    return rules, 'rules', rules, answer.get('problem')


def find_ref(state, text):
    """Replies quote the subject line, and the subject line carries the reference."""
    for ref in re.findall(r'req-[0-9a-f]{8}', str(text).lower()):
        if ref in state['requests']:
            return ref
    return ''


# Replies quote the letter they answer, and our letters name the very outcomes the rules look for: "the specific reason
# any part of this request is declined", "if you hold no record matching the details", "you have asked for an identity
# document". Read as the broker's words, a quoted reminder closes a request that is still open and a quoted answer counts
# as a second refusal. So every sentence the tool writes on a request is taken out of the reply before it is read.
def our_letters(state, request):
    """Everything this tool writes on a request, in its current words, the way a broker would quote it back."""
    profile, broker, law, ref = state['profile'], state['brokers'][request['broker']], request['law'], request['ref']
    letters = [request['subject'], request['body'], templates.form_text(profile, law, ref), templates.ID_WALL]
    letters += [templates.first_letter(profile, broker, law, ref, everything)[1] for everything in (None, True, False)]
    if request.get('sent_at'):
        letters += [templates.reminder_letter(profile, broker, law, request)[1]] + [templates.answer_letter(profile, broker, law, request, kind)[1] for kind in templates.ANSWERS]
        letters += [templates.final_notice(profile, broker, law, request)[1]] if laws.REGULATOR[law][0] else []
    return letters


def without_our_words(text, letters):
    """The reply with our sentences taken out, wherever they are quoted and however they are marked (>) or rewrapped."""
    def flat(words):
        return ' '.join(str(words).lower().replace('’', "'").split())
    reply = flat(re.sub(r'(?m)^[ \t]*(?:>[ \t]?)+', ' ', str(text)))
    for letter in letters:
        for sentence in {flat(part) for line in str(letter).splitlines() for part in re.split(r'(?<=[.!?])\s+', line)}:
            if len(sentence.split()) >= 3:  # whole sentences only, never a stray word that could be part of theirs
                reply = re.sub(r'(?<!\w)' + re.escape(sentence) + r'(?!\w)', ' ', reply)
    return reply


def read_reply(state, ref, text):
    """Record a broker's reply and say what to do. Returns the answer to send, if there is one."""
    profile = person.need_profile(state)
    if not str(text).strip():
        raise errors.Oops('That reply is empty. Paste what the broker wrote.')
    ref = str(ref or '').strip() or find_ref(state, text)
    if not ref:
        raise errors.Oops('I cannot tell which request this reply is about. Give the reference: it is in the subject line and looks like req-1a2b3c4d.')
    request = state['requests'].get(ref)
    if not request:
        raise errors.Oops('No request with reference ' + ref + '.')
    if request['state'] == 'draft':
        raise errors.Oops('That letter has not been sent yet.')
    broker = state['brokers'][request['broker']]
    kind, read_by, rules_kind, problem = read_kind(without_our_words(text, our_letters(state, request)), state.get('learned', ()), profile)
    us_only = kind == 'out_of_region' and profile['place'] in regions.US
    if us_only:  # you live in the US: "Californians only" or "US residents only" is a refusal to honour your request, answered as one
        kind = 'refused'
    result = {'ref': ref, 'broker': broker['name'], 'kind': kind, 'meaning': MEANING[kind], 'answer': None,
              'read_by': read_by, 'rules_kind': rules_kind, 'classifier_problem': problem}
    # Who read it, when a model was involved: "(model)", "(model; rules said received)", "(rules; classifier unreachable)".
    who = ('model' + ('; rules said ' + rules_kind if rules_kind not in (None, 'unclear', kind) else '')) if read_by == 'model' else ('rules; ' + problem) if problem else ''
    records.log(request, 'Reply: ' + kind + (' (' + who + ')' if who else '') + (' (they say their rules cover only some US residents)' if us_only else '') + '.')
    if kind == 'unclear':
        result['meaning'] += ' Then teach me, so I read the next one myself: teach KIND "a few words from it". KIND is one of: ' + ', '.join(k for k in MEANING if k != 'unclear') + '.'
    broker_domain = addresses.email_domain(broker.get('email'))
    moved = next((a for a in re.findall(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', str(text).lower()) if kind == 'moved' and a != broker.get('email', '').lower() and broker_domain and addresses.email_domain(a) == broker_domain), '')
    # Their newer word makes what waits to go to them out of date (issues 49 and 50): a new excuse gets its own answer, and
    # "done", "nothing held", a bounce or a new address leaves nothing to send. "Received", a link to click or a reply
    # nobody can read changes nothing, so the mail waiting for them stays.
    out_of_date = bool(moved) or kind in ('done', 'no_record', 'bounced', 'out_of_region') or kind in templates.ANSWERS
    if out_of_date:  # what they say now replaces it; it is set aside, never counted as sent
        records.clear_mail(state, lambda item: item['ref'] == ref, sent=False)
    if moved:  # only an address on the broker's own domain is believed; anything else could be anyone
        broker['email'] = moved
        request.update(state='draft', draft=outbound.write_draft(profile, moved, request['subject'], request['body'], ref, 'request'))
        result['meaning'] += ' The letter now goes to ' + moved + '. It is on your send page.'
    elif kind in ('use_form', 'bounced') and addresses.form_url(broker):
        # You are right here, so filling their form beats arguing about it by email: the form they named, not just their home page.
        request.update(state='form', via='form', body=templates.form_text(profile, request['law'], ref))
        link = formcheck.form_link(text, broker, profile, ref) if kind == 'use_form' else ''
        if link:
            request['form_url'] = link
        result['form'] = formcheck.request_form(state, request)
        result['meaning'] += ' It is on your forms page now: run "forms".'
    elif kind in ('done', 'no_record', 'bounced'):
        request['state'] = kind
    elif kind == 'out_of_region':  # nothing to delete for someone living elsewhere: closed, never asked again, and the broker set aside for you
        request['state'] = 'not_applicable'
        for key in {request['broker'], broker.get('same_as')} - {None, ''}:
            regions.mark_out(state, key, ref)
        records.log(request, 'Closed as not applicable: they hold only people elsewhere.')
    elif kind == 'received':
        request['state'] = 'acknowledged' if request['state'] == 'sent' else request['state']
    elif kind in templates.ANSWERS:
        if kind in request['answers'] or 'final_notice' in request['answers']:
            # They said it twice. One final notice, then the regulator.
            request['state'] = 'refused'
            if 'final_notice' in request['answers']:
                result['meaning'] += ' You already sent the final notice. See "chase" for where to complain.'
            elif laws.REGULATOR[request['law']][0]:
                subject, body = templates.final_notice(profile, broker, request['law'], request)
                request['answers'].append('final_notice')
                request['notice_due'] = clock.now() + laws.NOTICE_DAYS * clock.DAY
                result['answer'] = {'to': broker['email'], 'subject': subject, 'body': body, 'draft': records.queue(state, profile, broker, ref, 'final-notice', subject, body), 'kind': 'final_notice'}
                records.log(request, 'Final notice written. They have ' + str(laws.NOTICE_DAYS) + ' days.')
            else:
                result['meaning'] += ' ' + laws.REGULATOR[request['law']][1]
        else:
            subject, body = templates.answer_letter(profile, broker, request['law'], request, kind)
            request['answers'].append(kind)
            request['state'] = 'answered'
            result['answer'] = {'to': broker['email'], 'subject': subject, 'body': body, 'draft': records.queue(state, profile, broker, ref, 'answer-' + kind, subject, body), 'kind': kind}
            records.log(request, 'Answer written (' + kind + ').')
    return result
