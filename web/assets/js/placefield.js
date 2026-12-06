// The place field of the profile form: one combobox that suggests cities, regions and countries from this server's own gazetteer.
// The browser only ever calls this instance (GET /api/places); an online lookup, if the operator turned it on, happens on the server.
// Pattern: the WAI-ARIA "editable combobox with list autocomplete" (input role=combobox, listbox popup, aria-activedescendant).
import { api } from './api.js';
import { debounce, h, replace } from './dom.js';
import { attempt, checkbox, field, link, select, toast } from './ui.js';

let count = 0;

export function placeField({ profile = {}, lawSelect }) {
  const uid = `place${++count}`;
  const listId = `${uid}-list`;
  const helpId = `${uid}-help`;
  const statusId = `${uid}-status`;

  // state: `picked` is the suggestion chosen (or the saved profile's place until the text is edited); null means free text
  let picked = profile.country ? { city: profile.city || '', region: profile.region || '', country: profile.country, label: '' } : null;
  let items = [];
  let active = -1;
  let serial = 0;
  let countries = [];

  const text = [profile.city, profile.region, profile.country].filter(Boolean).join(', ');
  const box = h('input', {
    id: uid, class: 'input', type: 'text', role: 'combobox', value: text, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false',
    'aria-autocomplete': 'list', 'aria-expanded': 'false', 'aria-controls': listId, 'aria-describedby': helpId, 'aria-haspopup': 'listbox', maxlength: 120,
  });
  const list = h('ul', { id: listId, class: 'combo__list', role: 'listbox', 'aria-label': 'Suggested places', hidden: true });
  const status = h('p', { id: statusId, class: 'visually-hidden', role: 'status', 'aria-live': 'polite' });

  // the country list, for a place that matches no suggestion
  const countrySelect = select([['', 'Choose the country']], '', { name: 'country-code' });
  const countryField = field('Country', countrySelect, 'Needed when you type your own place, so the right law can be worked out.');
  const syncCountry = () => { countryField.hidden = Boolean(picked) || !countries.length; };

  const setLaw = (key) => { if (key && [...lawSelect.options].some((o) => o.value === key)) lawSelect.value = key; };

  function close() {
    list.hidden = true;
    box.setAttribute('aria-expanded', 'false');
    box.removeAttribute('aria-activedescendant');
    active = -1;
  }

  function setActive(index) {
    for (const [i, el] of [...list.children].entries()) el.setAttribute('aria-selected', String(i === index));
    active = index;
    if (index >= 0) {
      box.setAttribute('aria-activedescendant', `${uid}-opt-${index}`);
      list.children[index].scrollIntoView({ block: 'nearest' });
    } else box.removeAttribute('aria-activedescendant');
  }

  function open() {
    list.hidden = !items.length;
    box.setAttribute('aria-expanded', String(items.length > 0));
  }

  function pick(place) {
    picked = place;
    box.value = place.label;
    setLaw(place.law);
    close();
    syncCountry();
    status.textContent = `${place.label} chosen. The law is set to match; you can change it.`;
  }

  function render(places) {
    items = places;
    replace(list, ...places.map((place, i) => {
      const li = h('li', { id: `${uid}-opt-${i}`, class: 'combo__option', role: 'option', 'aria-selected': 'false' },
        h('span', null, place.label),
        place.kind !== 'city' || place.online ? h('span', { class: 'combo__tag' }, [place.kind !== 'city' ? place.kind : '', place.online ? 'found online' : ''].filter(Boolean).join(', ')) : null);
      li.addEventListener('mousedown', (event) => { event.preventDefault(); pick(place); });  // keep focus in the input
      return li;
    }));
    active = -1;
    box.removeAttribute('aria-activedescendant');
    open();
    status.textContent = places.length
      ? `${places.length} ${places.length === 1 ? 'suggestion' : 'suggestions'}. Use the up and down arrow keys, then Enter.`
      : 'No suggestions. What you typed is kept as your city; choose the country below.';
  }

  const lookup = debounce(async () => {
    const q = box.value.trim();
    const mine = ++serial;
    if (q.length < 2) { render([]); close(); status.textContent = ''; return; }
    try {
      const { places } = await api.get(`/api/places?q=${encodeURIComponent(q)}`);
      if (mine === serial && document.activeElement === box) render(places);   // an older answer is dropped
    } catch {
      if (mine === serial) { render([]); close(); }
    }
  }, 150);

  box.addEventListener('input', () => {
    picked = null;   // typing again means free text until a suggestion is picked
    serial++;        // and an answer still on its way is out of date
    syncCountry();
    lookup();
  });
  box.addEventListener('keydown', (event) => {
    const isOpen = !list.hidden;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!isOpen && items.length) open();
      if (items.length) setActive((active + 1) % items.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (!isOpen && items.length) open();
      if (items.length) setActive(active <= 0 ? items.length - 1 : active - 1);
    } else if (event.key === 'Enter' && isOpen && active >= 0) {
      event.preventDefault();
      pick(items[active]);
    } else if (event.key === 'Escape' && isOpen) {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
  });
  box.addEventListener('blur', close);
  box.addEventListener('focus', () => { if (items.length && !picked) open(); });

  countrySelect.addEventListener('change', () => {
    const chosen = countries.find((c) => c.code === countrySelect.value);
    if (chosen) setLaw(chosen.law);
  });

  const help = 'Type a city, a region or a country and pick a suggestion. Or type your own place and choose the country below.';
  const combo = h('div', { class: 'field' },
    h('label', { for: uid }, 'Where you live'),
    h('div', { class: 'combo' }, box, list),
    h('p', { class: 'field__help', id: helpId }, help),
    status);

  // the credit and the operator's online lookup choice
  const credit = h('p', { class: 'field__help' }, 'Place names from ', link('GeoNames', 'https://www.geonames.org/', { external: true }), ', licensed ',
    link('CC BY 4.0', 'https://creativecommons.org/licenses/by/4.0/', { external: true }), '.');
  const online = checkbox('Also look up places this list lacks, online', false, { disabled: true });
  const onlineNote = h('p', { class: 'field__help' });
  const onlineBlock = h('details', null, h('summary', null, 'Online lookup'), h('div', { class: 'stack-s' }, online.el, onlineNote));
  onlineBlock.hidden = true;

  function showSettings(s) {
    onlineBlock.hidden = false;
    online.box.disabled = Boolean(s.geocoder_problem);
    online.box.checked = s.online;
    onlineNote.textContent = s.geocoder_problem
      ? s.geocoder_problem
      : `Off by default. When on, what you type here is sent from this server (never from your browser) to ${s.geocoder_host}, only after 3 characters and when the list has fewer than 3 matches, at most once a second.`;
    if (s.built) credit.append(` List built ${s.built}.`);
    if (!s.available) credit.append(' The place list is not installed on this server: type your city and choose the country.');
  }
  online.box.addEventListener('change', async () => {
    const wanted = online.box.checked;
    const saved = await attempt(() => api.put('/api/places/settings', { online: wanted }), wanted ? 'Online lookup is on.' : 'Online lookup is off.');
    if (saved) showSettings(saved); else online.box.checked = !wanted;
  });

  const lawField = field('Which law applies', lawSelect, 'This follows where you live. It is filled in when you pick a place; change it if you know better.');
  const block = h('div', { class: 'stack-s' }, combo, h('div', { class: 'grid-fields' }, countryField, lawField), credit, onlineBlock);
  syncCountry();

  Promise.all([api.get('/api/places/countries'), api.get('/api/places/settings')]).then(([c, s]) => {
    countries = c.countries || [];
    for (const country of countries) countrySelect.append(h('option', { value: country.code }, country.name));
    const known = countries.find((c2) => c2.name.toLowerCase() === (profile.country || '').toLowerCase());
    if (known) countrySelect.value = known.code;
    syncCountry();
    showSettings(s);
  }).catch(() => { syncCountry(); });

  return {
    el: block,
    // What the form sends: the picked place, or the typed text as the city plus the chosen country.
    values() {
      const typed = box.value.trim();
      if (picked) return { city: picked.city, region: picked.region, country: picked.country };
      const [city = '', ...rest] = typed.split(',').map((part) => part.trim()).filter(Boolean);
      const chosen = countries.find((c) => c.code === countrySelect.value);
      return { city, region: rest.join(', '), country: chosen ? chosen.name : '' };
    },
    // Asks for the country when no suggestion was picked, so the law can be worked out. False (with a message) when it is missing.
    check() {
      if (!picked && countries.length && !countrySelect.value) {
        toast('Choose your country, so the right law can be worked out.', 'error');
        countrySelect.focus();
        return false;
      }
      return true;
    },
  };
}
