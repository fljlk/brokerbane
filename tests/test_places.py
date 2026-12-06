"""The place field's server side: the gazetteer build, the search, the law table, the routes and the opt-in online lookup.

The tests build a small gazetteer from made-up GeoNames-shaped files; nothing is downloaded and nothing leaves the machine.
"""
import importlib.util
import zipfile
from pathlib import Path

import pytest
from fakes import ScriptedProvider, say
from fastapi.testclient import TestClient

from brokerbane import places
from brokerbane.app import create_app
from brokerbane.core import laws
from brokerbane.places import Gazetteer, PlaceSearch, law_for
from brokerbane.services import Services

H = {'X-Brokerbane': '1'}
PASSWORD = 'correct horse battery staple'

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('build_places', ROOT / 'scripts' / 'build_places.py')
build_places = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_places)

# geonameid, name, ascii, alternates, lat, lon, class, code, country, cc2, admin1, admin2, admin3, admin4, population, ...
CITIES = [
    (1, 'Lyon', 'Lyon', 'Lione,Lyons,Лион,里昂', 'FR', 'B8', 513275),
    (2, 'München', 'Munich', 'Munich,Muenchen,Munchen,Monachium,München,慕尼黑', 'DE', '02', 1260391),
    (3, 'Oakland', 'Oakland', '', 'US', 'CA', 390724),
    (4, 'Austin', 'Austin', '', 'US', 'TX', 790390),
    (5, 'Québec', 'Quebec', 'Quebec City,Ville de Quebec', 'CA', '10', 531902),
    (6, 'Toronto', 'Toronto', '', 'CA', '08', 2731571),
    (7, 'London', 'London', 'Londres,Londra', 'GB', 'ENG', 8961989),
    (8, 'Portland', 'Portland', '', 'US', 'OR', 652503),
    (9, 'Portland', 'Portland', '', 'US', 'ME', 66215),
    (10, 'Port-au-Prince', 'Port-au-Prince', '', 'HT', '09', 987310),
    (11, 'São Paulo', 'Sao Paulo', 'Sao Paulo,San Pablo', 'BR', '27', 12400232),
    (12, 'Auckland', 'Auckland', '', 'NZ', 'E7', 1346091),
    (13, 'Saint-Martin-de-Ré', 'Saint-Martin-de-Re', '', 'FR', 'B8', 2500),
    (14, 'Lyonnais Hameau', 'Lyonnais Hameau', '', 'FR', 'B8', 1500),
    (15, 'Lyon', 'Lyon', '', 'US', 'TX', 1200),
    (16, 'Vienna', 'Vienna', 'VIE,Wien,Vienne,Bec,wyn', 'AT', '09', 1691468),
    (17, 'Wiener Neustadt', 'Wiener Neustadt', '', 'AT', '03', 46348),
    (18, 'Durban', 'Durban', 'Port Natal,eThekwini', 'ZA', '02', 3120282),
]
ADMIN1 = [('FR.B8', 'Auvergne-Rhône-Alpes'), ('DE.02', 'Bavaria'), ('US.CA', 'California'), ('US.TX', 'Texas'), ('US.OR', 'Oregon'),
          ('US.ME', 'Maine'), ('CA.10', 'Quebec'), ('CA.08', 'Ontario'), ('GB.ENG', 'England'), ('HT.09', 'Ouest'), ('BR.27', 'São Paulo'),
          ('NZ.E7', 'Auckland'), ('AT.09', 'Vienna'), ('AT.03', 'Lower Austria'), ('ZA.02', 'KwaZulu-Natal')]
COUNTRIES = [('FR', 'France', 64000000), ('DE', 'Germany', 83000000), ('US', 'United States', 331000000), ('CA', 'Canada', 38000000),
             ('GB', 'United Kingdom', 67000000), ('HT', 'Haiti', 11000000), ('BR', 'Brazil', 212000000), ('NZ', 'New Zealand', 5000000),
             ('AT', 'Austria', 9000000), ('ZA', 'South Africa', 60000000)]


def write_sources(folder: Path) -> tuple[Path, Path, Path]:
    rows = []
    for number, name, ascii_name, alt, country, admin1, population in CITIES:
        rows.append('\t'.join([str(number), name, ascii_name, alt, '0', '0', 'P', 'PPL', country, '', admin1, '', '', '', str(population), '', '0', 'UTC', '2024-01-01']))
    cities = folder / 'cities1000.zip'
    with zipfile.ZipFile(cities, 'w') as archive:
        archive.writestr('cities1000.txt', '\n'.join(rows) + '\n')
    admin1 = folder / 'admin1CodesASCII.txt'
    admin1.write_text(''.join(f'{code}\t{name}\t{name}\t1\n' for code, name in ADMIN1), encoding='utf-8')
    countries = folder / 'countryInfo.txt'
    countries.write_text('# a comment\n' + ''.join(f'{iso}\t{iso}X\t1\t--\t{name}\tCapital\t1\t{pop}\tEU\n' for iso, name, pop in COUNTRIES), encoding='utf-8')
    return cities, admin1, countries


@pytest.fixture(scope='module')
def gazetteer(tmp_path_factory):
    folder = tmp_path_factory.mktemp('geonames')
    cities, admin1, countries = write_sources(folder)
    out = folder / 'places.sqlite'
    build_places.build(cities, admin1, countries, out, built='2026-12-05')
    return Gazetteer(out)


def labels(found):
    return [p['label'] for p in found]


# the build
def test_build_records_source_licence_and_date(gazetteer):
    meta = gazetteer.meta()
    assert meta['built'] == '2026-12-05'
    assert 'CC BY 4.0' in meta['licence'] and 'geonames' in meta['source'].lower()
    assert len(meta['sha256:cities1000']) == 64


def test_build_keeps_latin_alternates_only_and_is_repeatable(tmp_path):
    cities, admin1, countries = write_sources(tmp_path)
    counts = build_places.build(cities, admin1, countries, tmp_path / 'a.sqlite', built='2026-12-05')
    build_places.build(cities, admin1, countries, tmp_path / 'b.sqlite', built='2026-12-05')
    assert counts == {'city': len(CITIES), 'region': len(ADMIN1), 'country': len(COUNTRIES)}
    assert (tmp_path / 'a.sqlite').read_bytes() == (tmp_path / 'b.sqlite').read_bytes()
    assert build_places.alternates('Lyon', 'Lyon', 'Lione,Лион,里昂,Lyon,LYON,12345,ab', 5000) == 'qaltq Lione qaltq'


def test_codes_and_lower_case_romanisations_are_not_indexed():
    kept = build_places.alternates('Munich', 'Munich', 'MUC,mwnkh,mi wnik,Minga,Muenchen,München', 2_000_000).split()
    assert 'MUC' not in kept and 'mwnkh' not in kept and 'wnik' not in kept
    assert {'Minga', 'Muenchen', 'qaltq'} <= set(kept)
    assert build_places.ALT_SEP == places.ALT_SEP


def test_a_missing_gazetteer_finds_nothing(tmp_path):
    empty = Gazetteer(tmp_path / 'none.sqlite')
    assert empty.search('lyon') == [] and empty.countries() == [] and not empty.available


# the search
def test_typing_a_prefix_finds_the_city(gazetteer):
    found = gazetteer.search('lyo')
    assert 'Lyon, Auvergne-Rhône-Alpes, France' in labels(found)
    assert found[0]['kind'] == 'city' and found[0]['country_code'] == 'FR'


def test_other_languages_and_accents_match(gazetteer):
    assert labels(gazetteer.search('munich'))[0] == 'München, Bavaria, Germany'
    assert labels(gazetteer.search('munchen'))[0] == 'München, Bavaria, Germany'
    assert labels(gazetteer.search('Muenchen'))[0] == 'München, Bavaria, Germany'
    assert labels(gazetteer.search('sao pa'))[0].startswith('São Paulo')
    assert labels(gazetteer.search('quebec city'))[0].startswith('Québec')


def test_a_whole_name_in_another_language_comes_before_names_that_start_with_it(gazetteer):
    assert labels(gazetteer.search('wien'))[:2] == ['Vienna, Vienna, Austria', 'Wiener Neustadt, Lower Austria, Austria']
    assert labels(gazetteer.search('wiene')) == ['Wiener Neustadt, Lower Austria, Austria']


def test_one_word_of_a_longer_name_in_another_language_is_not_a_whole_name(gazetteer):
    found = labels(gazetteer.search('port'))
    assert found[0] == 'Port-au-Prince, Ouest, Haiti'  # Durban's "Port Natal" does not jump ahead
    assert labels(gazetteer.search('port natal'))[0] == 'Durban, KwaZulu-Natal, South Africa'


def test_a_region_and_a_country_can_be_picked_on_their_own(gazetteer):
    found = gazetteer.search('quebec')
    assert found[0]['kind'] == 'region' and found[0]['region'] == 'Quebec' and found[0]['city'] == ''
    assert (found[0]['country_code'], found[0]['region_code'], found[0]['law']) == ('CA', 'QC', 'quebec')
    assert any(p['kind'] == 'city' for p in found)
    france = gazetteer.search('franc')[0]
    assert france['kind'] == 'country' and france['label'] == 'France' and france['law'] == 'eu'


def test_same_name_twice_the_bigger_place_comes_first(gazetteer):
    assert labels(gazetteer.search('portland')) == ['Portland, Oregon, United States', 'Portland, Maine, United States']
    assert labels(gazetteer.search('port'))[0] == 'Port-au-Prince, Ouest, Haiti'


def test_ranking_is_whole_name_then_name_start_then_population(gazetteer):
    assert labels(gazetteer.search('lyo')) == ['Lyon, Auvergne-Rhône-Alpes, France', 'Lyonnais Hameau, Auvergne-Rhône-Alpes, France',
                                               'Lyon, Texas, United States']  # all start with "lyo": population decides
    assert labels(gazetteer.search('lyon')) == ['Lyon, Auvergne-Rhône-Alpes, France', 'Lyon, Texas, United States',
                                                'Lyonnais Hameau, Auvergne-Rhône-Alpes, France']  # the whole name typed comes first


def test_a_comma_narrows_by_region_or_country(gazetteer):
    assert labels(gazetteer.search('lyon, texas')) == ['Lyon, Texas, United States']
    assert labels(gazetteer.search('lyon, fra'))[0] == 'Lyon, Auvergne-Rhône-Alpes, France' and 'Lyon, Texas, United States' not in labels(gazetteer.search('lyon, fra'))
    assert gazetteer.search('portland, maine')[0]['region_code'] == 'ME'


def test_search_is_capped_and_short_or_odd_input_is_safe(gazetteer):
    assert len(gazetteer.search('a', 8)) == 0
    assert len(gazetteer.search('au', 2)) <= 2
    for odd in ('', '   ', '"', '* OR 1', 'NEAR(', '^', '{name}:x', "'; DROP TABLE place; --"):
        assert isinstance(gazetteer.search(odd), list)


def test_the_country_list(gazetteer):
    countries = gazetteer.countries()
    assert [c['name'] for c in countries] == sorted((c[1] for c in COUNTRIES), key=str.casefold)
    assert {c['code']: c['law'] for c in countries}['FR'] == 'eu'


# the law table
@pytest.mark.parametrize(('country', 'region', 'key'), [
    ('FR', '', 'eu'), ('DE', 'BY', 'eu'), ('NO', '', 'eu'), ('IS', '', 'eu'), ('LI', '', 'eu'),
    ('GB', 'ENG', 'uk'),
    ('US', 'CA', 'california'), ('US', 'TX', 'us_other'), ('US', '', 'us_other'),
    ('CA', 'QC', 'quebec'), ('CA', 'ON', 'canada_other'), ('CA', '', 'canada_other'),
    ('BR', '27', 'brazil'), ('AU', 'NSW', 'australia'), ('CH', 'ZH', 'switzerland'), ('MX', '09', 'mexico'), ('ZA', '08', 'south_africa'),
    ('JP', '13', 'japan'), ('CL', '12', 'chile'), ('AR', '07', 'argentina'), ('CO', '34', 'colombia'), ('EC', '10', 'ecuador'),
    ('PE', '15', 'peru'), ('UY', '10', 'uruguay'), ('IL', 'TA', 'israel'), ('IN', 'MH', 'india'),
    ('NZ', 'E7', 'other'), ('TR', '34', 'other'), ('', '', 'other'),
])
def test_law_table(country, region, key):
    assert law_for(country, region) == key


def test_every_law_key_exists_and_every_eu_state_is_listed():
    assert {law_for(c) for c in ('FR', 'GB', 'US', 'CA', 'NZ', *places.COUNTRY_LAW)} <= set(laws.PLACES)
    assert len(places.EU_EEA) == 30  # 27 EU states plus Iceland, Liechtenstein and Norway
    assert set(places.COUNTRY_LAW.values()) | {'eu', 'california', 'us_other', 'quebec', 'canada_other', 'other'} == set(laws.PLACES)


def test_picked_places_carry_their_law(gazetteer):
    law = {p['label']: p['law'] for p in gazetteer.search('oakland') + gazetteer.search('austin') + gazetteer.search('toronto') + gazetteer.search('london')}
    assert law['Oakland, California, United States'] == 'california'
    assert law['Austin, Texas, United States'] == 'us_other'
    assert law['Toronto, Ontario, Canada'] == 'canada_other'
    assert law['London, England, United Kingdom'] == 'uk'
    assert gazetteer.search('auckland')[0]['law'] == 'other'


# the routes
@pytest.fixture
def services(settings):
    return Services(settings, network=False, provider_factory=lambda config: ScriptedProvider([say('Hello.')]))


@pytest.fixture
def client(services):
    with TestClient(create_app(services.settings, services=services, start_background=False)) as c:
        yield c


@pytest.fixture
def api(client, services, gazetteer):
    assert client.post('/api/auth/setup', json={'password': PASSWORD}, headers=H).status_code == 200
    services.places = PlaceSearch(services.db, gazetteer)
    return client


def test_places_need_a_session(client):
    assert client.get('/api/places?q=lyo').status_code == 401
    assert client.get('/api/places/countries').status_code == 401


def test_search_route(api):
    body = api.get('/api/places', params={'q': 'lyo'}).json()
    first = body['places'][0]
    assert first == {'kind': 'city', 'city': 'Lyon', 'region': 'Auvergne-Rhône-Alpes', 'country': 'France', 'country_code': 'FR',
                     'region_code': 'B8', 'law': 'eu', 'label': 'Lyon, Auvergne-Rhône-Alpes, France', 'online': False}
    assert len(api.get('/api/places', params={'q': 'a'}).json()['places']) == 0
    assert api.get('/api/places').json() == {'places': []}


def test_country_route(api):
    countries = api.get('/api/places/countries').json()['countries']
    assert {'code': 'FR', 'name': 'France', 'law': 'eu'} in countries


def test_online_lookup_is_off_by_default_and_the_toggle_is_saved(api):
    assert api.get('/api/places/settings').json()['online'] is False
    assert api.get('/api/places/settings').json()['geocoder_host'] == 'photon.komoot.io'
    assert api.put('/api/places/settings', json={'online': True}, headers=H).json()['online'] is True
    assert api.get('/api/places/settings').json()['online'] is True
    assert api.put('/api/places/settings', json={'online': 'yes'}, headers=H).status_code == 400
    assert api.put('/api/places/settings', json={'online': False}, headers=H).json()['online'] is False


def test_profile_saved_from_a_free_text_city_and_a_country(api, services):
    person = services.people.first().id
    body = {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'city': 'Le Petit Hameau', 'region': '', 'country': 'France', 'place': 'eu'}
    saved = api.put(f'/api/p/{person}/profile', json=body, headers=H)
    assert saved.status_code == 200
    assert saved.json()['profile']['city'] == 'Le Petit Hameau' and saved.json()['profile']['place'] == 'eu'


# the online lookup
PHOTON = {'features': [
    {'properties': {'name': 'Saint-Martin-de-Valgalgues', 'type': 'city', 'state': 'Auvergne-Rhône-Alpes', 'country': 'France', 'countrycode': 'FR'}},
    {'properties': {'name': 'Mill Valley', 'type': 'city', 'state': 'California', 'country': 'United States', 'countrycode': 'US'}},
    {'properties': {'name': 'Main Street', 'type': 'street', 'country': 'France', 'countrycode': 'FR'}},
    {'properties': {'name': 'Somewhere', 'type': 'city', 'state': 'X', 'country': 'Nowhere'}},
    'junk',
]}


class FakeGeocoder:
    def __init__(self, answer=None, fail=False):
        self.calls, self.answer, self.fail = [], PHOTON if answer is None else answer, fail

    def __call__(self, url, params):
        self.calls.append((url, dict(params)))
        if self.fail:
            raise OSError('down')
        return self.answer


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def online_search(gazetteer, db, geocoder, clock=None, enabled=True, url=None):
    found = PlaceSearch(db, gazetteer, http_get=geocoder, clock=clock or Clock(), geocoder_url=url)
    if enabled:
        found.set_online(True)
    return found


def test_lookup_off_sends_nothing(gazetteer, db):
    geocoder = FakeGeocoder()
    found = online_search(gazetteer, db, geocoder, enabled=False)
    assert found.search('Zzzzzzville') == []
    assert geocoder.calls == []


def test_lookup_on_asks_once_and_marks_what_it_found(gazetteer, db):
    geocoder = FakeGeocoder()
    found = online_search(gazetteer, db, geocoder)
    results = found.search('Saint-Martin-de')  # the bundled search finds one place
    assert len(geocoder.calls) == 1
    assert geocoder.calls[0][0] == 'https://photon.komoot.io/api' and geocoder.calls[0][1]['q'] == 'Saint-Martin-de'
    assert results[0]['label'] == 'Saint-Martin-de-Ré, Auvergne-Rhône-Alpes, France' and results[0]['online'] is False
    online = [r for r in results if r['online']]
    assert [r['label'] for r in online] == ['Saint-Martin-de-Valgalgues, Auvergne-Rhône-Alpes, France', 'Mill Valley, California, United States']
    assert online[0]['law'] == 'eu' and online[1]['law'] == 'california' and online[1]['region_code'] == 'CA'


def test_lookup_waits_for_three_characters_and_for_few_local_results(gazetteer, db):
    geocoder = FakeGeocoder()
    found = online_search(gazetteer, db, geocoder)
    assert found.search('zz') == [] and geocoder.calls == []
    # "por" matches Portland twice, Port-au-Prince and Durban (Port Natal): enough local places, so no request is made
    assert len(found.search('por')) >= 3 and geocoder.calls == []
    found.search('Zzz')  # three characters and nothing local: now it asks
    assert len(geocoder.calls) == 1


def test_lookup_is_limited_to_one_request_a_second_for_the_instance(gazetteer, db):
    geocoder, clock = FakeGeocoder(), Clock()
    found = online_search(gazetteer, db, geocoder, clock)
    found.search('Zzzzzzville')
    clock.now += 0.4
    assert [r for r in found.search('Yyyyyyville') if r['online']] == []  # too soon: skipped, not queued
    assert len(geocoder.calls) == 1
    clock.now += 0.7
    found.search('Xxxxxxville')
    assert len(geocoder.calls) == 2


def test_a_geocoder_that_fails_or_answers_oddly_changes_nothing(gazetteer, db):
    assert online_search(gazetteer, db, FakeGeocoder(fail=True)).search('Zzzzzzville') == []
    assert online_search(gazetteer, db, FakeGeocoder(answer='not json shaped')).search('Zzzzzzville') == []
    assert online_search(gazetteer, db, FakeGeocoder(answer={'features': 'x'})).search('Zzzzzzville') == []


def test_nominatims_public_server_is_never_used(gazetteer, db):
    geocoder = FakeGeocoder()
    for url in ('https://nominatim.openstreetmap.org/search', 'https://NOMINATIM.openstreetmap.org', 'ftp://example.invalid/x'):
        found = PlaceSearch(db, gazetteer, http_get=geocoder, clock=Clock(), geocoder_url=url)
        with pytest.raises(places.Problem):
            found.set_online(True)
        db.set_setting(places.SETTING, True)  # even if the setting was somehow on, nothing is sent
        assert found.search('Zzzzzzville') == []
        db.set_setting(places.SETTING, None)
    assert geocoder.calls == []


def test_the_geocoder_address_comes_from_the_environment(gazetteer, db, monkeypatch):
    monkeypatch.setenv('BROKERBANE_GEOCODER_URL', 'https://geocoder.example.net/api')
    geocoder = FakeGeocoder()
    found = online_search(gazetteer, db, geocoder)
    found.search('Zzzzzzville')
    assert geocoder.calls[0][0] == 'https://geocoder.example.net/api'
    assert found.settings()['geocoder_host'] == 'geocoder.example.net'


def test_route_adds_online_places_only_when_enabled(api, services, gazetteer):
    geocoder = FakeGeocoder()
    services.places = online_search(gazetteer, services.db, geocoder, enabled=False)
    assert api.get('/api/places', params={'q': 'Zzzzzzville'}).json()['places'] == []
    assert geocoder.calls == []
    api.put('/api/places/settings', json={'online': True}, headers=H)
    body = api.get('/api/places', params={'q': 'Zzzzzzville'}).json()['places']
    assert body and all(p['online'] for p in body) and len(body) <= 8


# the bundled file, when it has been built (scripts/build_places.py)
bundled = pytest.mark.skipif(not places.PLACES_DB.exists(), reason='brokerbane/data/places.sqlite is not built')


@bundled
def test_bundled_gazetteer_spec_scenarios():
    real = Gazetteer()
    assert 'Lyon, Auvergne-Rhône-Alpes, France' in labels(real.search('lyo'))
    assert labels(real.search('munich'))[0].startswith('Munich, Bavaria, Germany')
    assert labels(real.search('münchen'))[0].startswith('Munich, Bavaria, Germany')
    assert labels(real.search('wien'))[0].startswith('Vienna')
    assert not labels(real.search('paris'))[1].startswith('Warsaw')  # "Paris of the North" and the like stay out of the way
    assert 'Quebec' in [p['region'] for p in real.search('quebec') if p['kind'] == 'region']
    assert any(p['label'].startswith('Oakland, California') and p['law'] == 'california' for p in real.search('oakland'))
    assert any(p['label'].startswith('Austin, Texas') and p['law'] == 'us_other' for p in real.search('austin'))
    assert real.search('port')
    assert real.meta()['licence'].startswith('CC BY 4.0')
    assert places.PLACES_DB.stat().st_size < 15_000_000
