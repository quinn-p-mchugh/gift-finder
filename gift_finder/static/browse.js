// Browsing for report.html: groups, filters, search, currency, shortlist.
// Inlined into the page by browse_page.py after the vendored libraries
// (itemsjs for filters and search, Floating UI for placing explanations),
// so the page works offline. Nothing here ranks finds: every order is one
// the reader picks.

'use strict';

const FINDS = JSON.parse(document.getElementById('data').textContent);
const SETTINGS = JSON.parse(document.getElementById('settings').textContent);
const FACETS = SETTINGS.facets;
const RATES = SETTINGS.rates.per_eur;
const BAND_LIMITS_USD = [25, 50, 100, 250];
const GROUP_PREVIEW = 3;
const PAGE = { sites: 30, all: 60 };
const VALUES_SHOWN = 12;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const SEP = ' > '; // joins the levels of "What it is" (kind > group > subgroup)
const STORE_KEYS = { shortlist: 'gift-finder:shortlist', hidden: 'gift-finder:hidden', currency: 'gift-finder:currency', topHidden: 'gift-finder:top-hidden' };

const $ = s => document.querySelector(s);
// Only web addresses become links; anything else (javascript:, data:) links nowhere.
const safeUrl = u => (/^https?:\/\//i.test(String(u ?? '')) ? String(u) : '#');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// ---------------------------------------------------------------- storage
// Shortlist and hidden finds live in this browser only. Storage can be
// missing or blocked (private windows, some file:// setups): then they last
// until the page is closed.
const memory = {};
function load(key, fallback) {
  try { const v = localStorage.getItem(key); return v === null ? fallback : JSON.parse(v); } catch (e) { return memory[key] ?? fallback; }
}
function save(key, value) {
  memory[key] = value;
  try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* kept in memory */ }
}
const shortlist = new Set(load(STORE_KEYS.shortlist, []));
const hidden = new Set(load(STORE_KEYS.hidden, []));

// ---------------------------------------------------------------- data
FINDS.forEach((f, i) => {
  f.id = i + 1; // itemsjs loses an item whose id is 0
  f.key = `${f.site}|${f.title}|${f.link}`;
  f.folders = f.folder ? String(f.folder).split(' | ') : [];
  // Every level a find sits in, so ticking "Shop" or "Shop > Clothing" both find it.
  const levels = [f.kind, ...(f.category ? String(f.category).split(SEP) : [])];
  f.kind_paths = levels.map((_, i) => levels.slice(0, i + 1).join(SEP));
  f.amount = f.price_amount === null || f.price_amount === '' ? null : Number(f.price_amount);
});
const facetFields = FACETS.map(f => (f.tree ? `${f.key}_paths` : f.multi ? `${f.key}s` : f.key));
const engine = itemsjs(FINDS, {
  aggregations: Object.fromEntries(FACETS.map((f, i) => [facetFields[i], { conjunction: false, size: 5000 }])),
  searchableFields: ['title', 'snippet', 'site_name', 'saved_title', 'folder', 'kind', 'category', 'platform', 'matched'],
});
const fieldOf = key => facetFields[FACETS.findIndex(f => f.key === key)];

// ---------------------------------------------------------------- state
const state = {
  q: '', view: 'sites', sort: 'saved', currency: SETTINGS.currency,
  filters: {}, bands: new Set(), min: '', max: '', shortlistOnly: false, showHidden: false,
  open: new Set(FACETS.filter(f => f.open).map(f => f.key).concat(['price'])),
  expanded: new Set(), allValues: new Set(), branches: new Set(), shown: 0, shuffle: null, justShuffled: false,
  treeFind: '', // words typed in the search box of "What it is"
};

// ---------------------------------------------------------------- money
const formatters = {};
function money(value, currency) {
  if (!currency) return String(value);
  const key = currency;
  try {
    formatters[key] = formatters[key] || new Intl.NumberFormat(undefined, { style: 'currency', currency });
    return formatters[key].format(value);
  } catch (e) { return `${value.toFixed(2)} ${currency}`; }
}
function convert(amount, from, to) {
  if (amount === null) return null;
  if (amount === 0) return 0;
  if (!RATES[from] || !RATES[to]) return null;
  return amount * RATES[to] / RATES[from];
}
const priceIn = f => { const v = convert(f.amount, f.price_currency, state.currency); return Number.isFinite(v) ? v : null; };

// Round a limit to a friendly number in the chosen currency (25 USD is about 3,900 JPY, shown as 5,000).
function niceLimit(usd) {
  const raw = convert(usd, 'USD', state.currency) ?? usd;
  const power = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map(m => m * power).find(n => n >= raw * 0.95) || raw;
}
function bands() {
  const limits = BAND_LIMITS_USD.map(niceLimit);
  const m = v => money(v, state.currency).replace(/[.,]00(?!\d)/, '');
  const out = [{ key: 'free', label: 'Free', test: v => v === 0 }];
  limits.forEach((limit, i) => {
    const low = i === 0 ? 0 : limits[i - 1];
    out.push({ key: `b${i}`, label: i === 0 ? `Under ${m(limit)}` : `${m(low)} to ${m(limit)}`, test: v => v !== null && v > 0 && v >= low && v < limit });
  });
  const top = limits[limits.length - 1];
  out.push({ key: 'top', label: `${m(top)} and up`, test: v => v >= top });
  out.push({ key: 'none', label: 'No price listed', test: v => v === null });
  return out;
}
const bandOf = (f, list) => (list.find(b => b.test(priceIn(f))) || list[list.length - 1]).key;

// ---------------------------------------------------------------- searching
function restrictIds(withPrice) {
  const list = bands();
  const min = state.min === '' ? null : Number(state.min);
  const max = state.max === '' ? null : Number(state.max);
  const needed = withPrice && (state.bands.size || min !== null || max !== null);
  if (!needed && !state.shortlistOnly && state.showHidden) return undefined;
  return FINDS.filter(f => {
    if (!state.showHidden && hidden.has(f.key)) return false;
    if (state.shortlistOnly && !shortlist.has(f.key)) return false;
    if (!withPrice) return true;
    const v = priceIn(f);
    if (state.bands.size && !state.bands.has(bandOf(f, list))) return false;
    if (min !== null && (v === null || v < min)) return false;
    if (max !== null && (v === null || v > max)) return false;
    return true;
  }).map(f => f.id);
}
// itemsjs ignores the search text when it is given ids, so the text search
// runs first and its matches are combined with the other restrictions.
const textMatches = { q: null, ids: null };
function matchingText() {
  if (textMatches.q !== state.q) {
    const items = engine.search({ query: state.q, per_page: FINDS.length || 1 }).data.items;
    Object.assign(textMatches, { q: state.q, ids: new Set(items.map(f => f.id)) });
  }
  return textMatches.ids;
}
function run(withPrice) {
  const filters = {};
  for (const [key, values] of Object.entries(state.filters)) if (values.size) filters[fieldOf(key)] = [...values];
  let ids = restrictIds(withPrice);
  if (state.q) {
    const text = matchingText();
    ids = (ids || FINDS.map(f => f.id)).filter(id => text.has(id));
  }
  return engine.search({ filters, ids, per_page: FINDS.length || 1 });
}

// ---------------------------------------------------------------- sorting
function shuffleRanks() {
  if (!state.shuffle) {
    state.shuffle = new Map();
    const ids = FINDS.map(f => f.id);
    for (let i = ids.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [ids[i], ids[j]] = [ids[j], ids[i]]; }
    ids.forEach((id, rank) => state.shuffle.set(id, rank));
  }
  return state.shuffle;
}
// Draw a new random order, from any sort, and show its start. Focus stays on the button, so Enter repeats it.
function reshuffle() {
  state.sort = 'shuffle';
  state.shuffle = null;
  state.justShuffled = true;
  commit(true);
  window.scrollTo({ top: 0 });
}
function compareFinds(a, b) {
  const pa = priceIn(a), pb = priceIn(b);
  switch (state.sort) {
    case 'site': return a.site_name.localeCompare(b.site_name) || a.id - b.id;
    case 'title': return a.title.localeCompare(b.title);
    case 'low': return (pa ?? Infinity) - (pb ?? Infinity);
    case 'high': return (pb ?? -1) - (pa ?? -1);
    case 'shuffle': return shuffleRanks().get(a.id) - shuffleRanks().get(b.id);
    default: return String(b.saved).localeCompare(String(a.saved)) || a.id - b.id;
  }
}
function compareGroups(a, b) {
  const first = g => g.finds[0];
  if (state.sort === 'site' || state.sort === 'title') return a.name.localeCompare(b.name);
  if (state.sort === 'saved') return String(b.saved).localeCompare(String(a.saved)) || a.name.localeCompare(b.name);
  return compareFinds(first(a), first(b));
}
function groupFinds(items) {
  const groups = new Map();
  for (const f of items) {
    if (!groups.has(f.site)) groups.set(f.site, { site: f.site, name: f.site_name, finds: [], saved: '' });
    const g = groups.get(f.site);
    g.finds.push(f);
    if (String(f.saved) > g.saved) g.saved = String(f.saved);
  }
  return [...groups.values()].sort(compareGroups);
}

// ---------------------------------------------------------------- cards
function savedDate(value) {
  const m = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
  return m ? `${MONTHS[+m[2] - 1]} ${+m[3]}, ${m[1]}` : '';
}
function highlight(text, words) {
  if (!words) return esc(text);
  const at = text.toLowerCase().indexOf(words.toLowerCase());
  if (at < 0) return esc(text);
  return esc(text.slice(0, at)) + `<mark>${esc(text.slice(at, at + words.length))}</mark>` + esc(text.slice(at + words.length));
}
function priceHtml(f) {
  if (f.amount === null) return f.price ? `<span class=price>${esc(f.price)}</span>` : '';
  if (f.amount === 0) return '<span class=price>Free</span>';
  const from = /^from\b/i.test(f.price) ? 'from ' : '';
  const assumed = f.price_assumed === 'yes' ? ' <small title="The page wrote a bare $; read as this dollar">(dollars assumed)</small>' : '';
  if (f.price_currency === state.currency || !RATES[f.price_currency]) {
    return `<span class=price>${from}${esc(money(f.amount, f.price_currency))}${assumed}</span>`;
  }
  const converted = money(priceIn(f), state.currency);
  return `<span class=price title="Converted at reference rates; approximate">${from}≈ ${esc(converted)} <small>${esc(money(f.amount, f.price_currency))}</small>${assumed}</span>`;
}
function storeHome(url) {
  try { return new URL(url).origin + '/'; } catch (e) { return url; }
}
function shortPath(url) {
  try { const u = new URL(url); return (u.hostname.replace(/^www\./, '') + u.pathname).replace(/\/$/, ''); } catch (e) { return url; }
}
function whereHtml(f) {
  if (f.scope === 'saved link') return 'Your saved link';
  if (f.how_found === 'store catalogue') return `In the store's product list at <a href="${esc(safeUrl(storeHome(f.link)))}" target=_blank rel=noopener>${esc(shortPath(storeHome(f.link)))}</a>`;
  return `Found on <a href="${esc(safeUrl(f.found_on))}" target=_blank rel=noopener>${esc(shortPath(f.found_on))}</a>`;
}
function card(f, withSite) {
  const starred = shortlist.has(f.key), isHidden = hidden.has(f.key);
  const tags = [`<span class=tag>${esc(f.kind)}</span>`];
  if (f.giftable === 'yes') tags.push('<span class="tag gift">Sold as a gift</span>');
  const snippet = f.snippet && !f.title.toLowerCase().includes(String(f.snippet).toLowerCase()) ? f.snippet : '';
  return `<article class="card${isHidden ? ' hidden-find' : ''}" data-key="${esc(f.key)}">
    <h3><a href="${esc(safeUrl(f.link))}" target=_blank rel=noopener>${esc(f.title)}</a></h3>
    ${withSite ? `<div class=site>${esc(f.site_name)}</div>` : ''}
    <div class=tags>${tags.join('')}${priceHtml(f)}</div>
    ${snippet ? `<p class=snip>${highlight(snippet, f.matched)}</p>` : ''}
    <div class=meta>${whereHtml(f)} · ${esc(f.how_found)}</div>
    <div class=actions>
      <button class=act data-act=star aria-pressed=${starred}>${starred ? '★ Shortlisted' : '☆ Shortlist'}</button>
      <button class=act data-act=hide aria-pressed=${isHidden}>${isHidden ? 'Unhide' : 'Hide'}</button>
    </div></article>`;
}
function groupHeader(g) {
  const titles = [], urls = [], folders = new Set();
  for (const f of g.finds) {
    String(f.saved_title).split(' | ').forEach((t, i) => { if (t && !titles.includes(t)) { titles.push(t); urls.push(String(f.saved_url).split(' | ')[i] || ''); } });
    f.folders.forEach(x => folders.add(x));
  }
  const first = titles.length ? `From your bookmark <a href="${esc(safeUrl(urls[0]))}" target=_blank rel=noopener>${esc(titles[0])}</a>${titles.length > 1 ? ` and ${titles.length - 1} more` : ''}` : '';
  const bits = [first, [...folders].map(esc).join(', '), g.saved ? `Saved ${savedDate(g.saved)}` : ''].filter(Boolean);
  const gifts = g.finds.filter(f => f.giftable === 'yes').length;
  const counts = `${g.finds.length} find${g.finds.length === 1 ? '' : 's'}${gifts ? ` · ${gifts} sold as gift${gifts === 1 ? '' : 's'}` : ''}`;
  return `<div class=group-head><div><h2>${esc(g.name)}</h2><p class=saved>${bits.join(' · ')}</p></div><span class=counts>${counts}</span></div>`;
}
function groupHtml(g) {
  const finds = [...g.finds].sort(state.sort === 'saved' || state.sort === 'site' ? (a, b) => a.id - b.id : compareFinds);
  const open = state.expanded.has(g.site);
  const shown = open ? finds : finds.slice(0, GROUP_PREVIEW);
  const rest = finds.length - GROUP_PREVIEW;
  const more = rest > 0 ? `<button class="pill group-more" data-group="${esc(g.site)}" aria-expanded=${open}>${open ? 'Show fewer' : `Show ${rest} more from this site`}</button>` : '';
  return `<section class=group aria-label="${esc(g.name)}">${groupHeader(g)}<div class=finds>${shown.map(f => card(f, false)).join('')}</div>${more}</section>`;
}

// ---------------------------------------------------------------- results
function shortlistBar() {
  if (!state.shortlistOnly) return '';
  return `<div class=shortlist-bar><p><b>Your shortlist</b>: ${shortlist.size} find${shortlist.size === 1 ? '' : 's'}, kept in this browser.</p>
    <button class=pill data-act=copy>Copy for Google Sheets</button><button class=pill data-act=csv>Download .csv</button>
    <button class=pill data-act=clear-shortlist>Empty shortlist</button></div>`;
}
function renderResults(items, more) {
  const sorted = [...items].sort(compareFinds);
  const box = $('#results');
  if (!more) state.shown = 0;
  let html = '', total = 0;
  if (state.view === 'sites') {
    const groups = groupFinds(sorted);
    total = groups.length;
    html = groups.slice(0, state.shown + PAGE.sites).map(groupHtml).join('');
    state.shown = Math.min(total, state.shown + PAGE.sites);
  } else {
    total = sorted.length;
    html = `<div class=flat>${sorted.slice(0, state.shown + PAGE.all).map(f => card(f, true)).join('')}</div>`;
    state.shown = Math.min(total, state.shown + PAGE.all);
  }
  box.innerHTML = shortlistBar() + (total ? html : emptyHtml());
  $('#more').hidden = state.shown >= total;
}
function emptyHtml() {
  return `<div class=empty><p><b>No finds match.</b></p><p>Remove a filter above, or <button class=link-button data-act=clear-all>clear everything</button>.</p></div>`;
}

// ---------------------------------------------------------------- filters
function facetValues(buckets, facet) {
  const selected = state.filters[facet.key] || new Set();
  return buckets.filter(b => b.doc_count > 0 || selected.has(b.key))
    .sort((a, b) => b.doc_count - a.doc_count || String(a.key).localeCompare(String(b.key)));
}
function optionHtml(facet, value, count) {
  const selected = (state.filters[facet.key] || new Set()).has(value);
  const label = (facet.labels && facet.labels[value]) || value || '(none)';
  return `<label class="opt${count ? '' : ' zero'}"><input type=checkbox data-facet="${esc(facet.key)}" value="${esc(value)}" ${selected ? 'checked' : ''}>
    <span class=label>${esc(label)}</span><span class=n>${count}</span></label>`;
}
function facetBox(facet, inner, count) {
  const open = state.open.has(facet.key);
  const clear = count ? ` <button class=link-button data-clear="${esc(facet.key)}">Clear</button>` : '';
  return `<div class=facet data-facet-box="${esc(facet.key)}"><div class=head>
      <button class=toggle aria-expanded=${open} data-toggle="${esc(facet.key)}"><span class=name>${esc(facet.title)}${count ? ` (${count})` : ''}</span></button>
      ${clear}<button class=info popovertarget="tip-${esc(facet.key)}" aria-label="About ${esc(facet.title)}">i</button></div>
    <fieldset ${open ? '' : 'hidden'}><legend class=vh>${esc(facet.title)}</legend>${inner}</fieldset></div>`;
}
// ---------------------------------------------------------------- tree filter
// "What it is" nests groups under each kind. A group's options show when its
// ▸ button is pressed, and only when it splits into two or more groups with
// finds. Ticking a group replaces its kind (or a wider group) in the filter,
// so it narrows; the kind's box then shows as partly ticked.
const parentOf = path => path.split(SEP).slice(0, -1).join(SEP);
const lastLevel = path => path.split(SEP).pop();
function childrenOf(path, counts, selected) {
  return [...counts.keys()].filter(p => parentOf(p) === path && (counts.get(p) > 0 || selected.has(p)))
    .sort((a, b) => counts.get(b) - counts.get(a) || a.localeCompare(b));
}
// While searching, a group that holds a match opens to show only the matching
// groups inside it; a matching group itself opens and closes as usual.
function branchKids(path, counts, selected, match) {
  const leadsToMatch = Boolean(match && match.above.has(path));
  return childrenOf(path, counts, selected).filter(k => !leadsToMatch || match.hits.has(k) || match.above.has(k));
}
const canToggle = (path, counts, selected, match) =>
  !(match && match.above.has(path)) && branchKids(path, counts, selected, match).length > 1;
// Rows keep a space for the ▸ only when a row beside them has one, so their
// labels line up (as tree views do) and a list with nothing to open lines up
// with the search box and the other filters.
function branchList(facet, paths, counts, selected, match) {
  const space = paths.some(p => canToggle(p, counts, selected, match));
  return paths.map(p => branchHtml(facet, p, counts, selected, match, space)).join('');
}
function branchHtml(facet, path, counts, selected, match, space) {
  const leadsToMatch = Boolean(match && match.above.has(path));
  const kids = branchKids(path, counts, selected, match);
  const partial = [...selected].some(v => v.startsWith(path + SEP));
  const open = leadsToMatch || state.branches.has(path) || partial;
  const twisty = canToggle(path, counts, selected, match)
    ? `<button class=twisty data-branch="${esc(path)}" aria-expanded=${open} aria-label="${open ? 'Hide' : 'Show'} groups in ${esc(lastLevel(path))}">${open ? '▾' : '▸'}</button>`
    : space ? '<span class=twisty-space></span>' : '';
  const box = `<input type=checkbox data-facet="${esc(facet.key)}" value="${esc(path)}" ${selected.has(path) ? 'checked' : ''} ${partial ? 'data-partial' : ''}>`;
  const label = match && match.hits.has(path) ? highlight(lastLevel(path), state.treeFind) : esc(lastLevel(path));
  const row = `<div class=branch>${twisty}<label class="opt${counts.get(path) ? '' : ' zero'}">${box}
    <span class=label>${label}</span><span class=n>${counts.get(path) || 0}</span></label></div>`;
  const showKids = open && (leadsToMatch ? kids.length > 0 : kids.length > 1);
  const inner = showKids ? `<div class=twig>${branchList(facet, kids, counts, selected, leadsToMatch ? match : null)}</div>` : '';
  return row + inner;
}
// Groups whose own name holds the typed words (any level), and every group above them.
function treeMatches(counts, selected) {
  const term = state.treeFind.toLowerCase();
  const hits = new Set(), above = new Set();
  for (const [path, count] of counts) {
    if (!(count > 0 || selected.has(path)) || !lastLevel(path).toLowerCase().includes(term)) continue;
    hits.add(path);
    for (let up = parentOf(path); up; up = parentOf(up)) above.add(up);
  }
  return { hits, above };
}
function treeSearchBox(facet) {
  return `<input class=filter-box type=search data-tree-find="${esc(facet.key)}" value="${esc(state.treeFind)}" autocomplete=off
    placeholder="Search groups, like mugs" aria-label="Search the groups in ${esc(facet.title)}">`;
}
function treeHtml(facet, buckets) {
  const selected = state.filters[facet.key] || new Set();
  const counts = new Map(buckets.map(b => [String(b.key), b.doc_count]));
  const tops = childrenOf('', counts, selected);
  if (!tops.length) return '';
  if (state.treeFind) {
    const match = treeMatches(counts, selected);
    const found = tops.filter(p => match.hits.has(p) || match.above.has(p));
    const list = found.length ? branchList(facet, found, counts, selected, match)
      : `<p class=no-match>No groups match “${esc(state.treeFind)}”.</p>`;
    return facetBox(facet, treeSearchBox(facet) + list, selected.size);
  }
  const all = state.allValues.has(facet.key);
  const shown = all ? tops : tops.slice(0, VALUES_SHOWN);
  let inner = treeSearchBox(facet) + branchList(facet, shown, counts, selected, null);
  if (tops.length > VALUES_SHOWN) inner += `<button class=show-more-values data-all="${esc(facet.key)}">${all ? 'Show fewer' : `Show all ${tops.length}`}</button>`;
  return facetBox(facet, inner, selected.size);
}
// Ticking a path drops its wider and narrower paths from the filter.
function toggleTree(set, path) {
  if (set.has(path)) { set.delete(path); return; }
  for (const v of [...set]) if (path.startsWith(v + SEP) || v.startsWith(path + SEP)) set.delete(v);
  set.add(path);
}
function facetHtml(facet, buckets) {
  if (facet.tree) return treeHtml(facet, buckets);
  const values = facetValues(buckets, facet);
  if (!values.length) return '';
  const all = state.allValues.has(facet.key);
  const shown = all ? values : values.slice(0, VALUES_SHOWN);
  let inner = values.length > VALUES_SHOWN ? `<input class=filter-box placeholder="Find a ${esc(facet.title.toLowerCase())}" data-filter-box="${esc(facet.key)}">` : '';
  inner += shown.map(b => optionHtml(facet, b.key, b.doc_count)).join('');
  if (values.length > VALUES_SHOWN) inner += `<button class=show-more-values data-all="${esc(facet.key)}">${all ? 'Show fewer' : `Show all ${values.length}`}</button>`;
  return facetBox(facet, inner, (state.filters[facet.key] || new Set()).size);
}
function priceFacet(items) {
  const list = bands();
  const counts = Object.fromEntries(list.map(b => [b.key, 0]));
  items.forEach(f => { counts[bandOf(f, list)]++; });
  const facet = { key: 'price', title: 'Price' };
  let inner = `<div class=range><label>Min (${esc(state.currency)})<input type=number min=0 inputmode=decimal data-range=min value="${esc(state.min)}"></label>
    <label>Max (${esc(state.currency)})<input type=number min=0 inputmode=decimal data-range=max value="${esc(state.max)}"></label></div>`;
  inner += list.filter(b => counts[b.key] || state.bands.has(b.key)).map(b => `<label class=opt><input type=checkbox data-band="${b.key}" ${state.bands.has(b.key) ? 'checked' : ''}>
    <span class=label>${esc(b.label)}</span><span class=n>${counts[b.key]}</span></label>`).join('');
  return facetBox(facet, inner, state.bands.size + (state.min !== '' ? 1 : 0) + (state.max !== '' ? 1 : 0));
}
function renderFilters(aggregations, priceItems) {
  const main = [], more = [];
  FACETS.forEach((facet, i) => {
    const html = facetHtml(facet, (aggregations[facetFields[i]] || { buckets: [] }).buckets);
    (facet.more ? more : main).push(html);
    if (facet.key === 'kind') main.push(priceFacet(priceItems));
  });
  const hiddenCount = hidden.size;
  more.push(`<label class=opt><input type=checkbox data-show-hidden ${state.showHidden ? 'checked' : ''}><span class=label>Show hidden finds</span><span class=n>${hiddenCount}</span></label>`);
  const moreOpen = state.open.has('more');
  $('#filters').innerHTML = main.join('') + `<details class=more-filters ${moreOpen ? 'open' : ''}><summary>More filters</summary>${more.join('')}</details>`;
  document.querySelectorAll('#filters input[data-partial]').forEach(box => { box.indeterminate = true; });
  restoreFocus();
}

// ---------------------------------------------------------------- chips
function chipsHtml() {
  const chips = [];
  const chip = (text, data) => chips.push(`<li><button class=chip ${data} aria-label="Remove filter: ${esc(text)}">${esc(text)}<span aria-hidden=true>×</span></button></li>`);
  if (state.q) chip(`Search: ${state.q}`, 'data-remove=q');
  for (const facet of FACETS) {
    for (const v of state.filters[facet.key] || []) chip(`${facet.title}: ${(facet.labels && facet.labels[v]) || (facet.tree ? lastLevel(v) : v)}`, `data-remove=facet data-facet="${esc(facet.key)}" data-value="${esc(v)}"`);
  }
  const list = bands();
  for (const b of state.bands) chip(`Price: ${(list.find(x => x.key === b) || { label: b }).label}`, `data-remove=band data-value="${esc(b)}"`);
  if (state.min !== '') chip(`Min ${money(Number(state.min), state.currency)}`, 'data-remove=min');
  if (state.max !== '') chip(`Max ${money(Number(state.max), state.currency)}`, 'data-remove=max');
  if (state.shortlistOnly) chip('Shortlist only', 'data-remove=shortlist');
  if (chips.length > 1) chips.push('<li><button class="chip clear" data-act=clear-all>Clear all</button></li>');
  return chips.join('');
}

// ---------------------------------------------------------------- toggletips
// Each filter's "i" button opens a small panel next to it (the native popover
// attribute: Esc or a click elsewhere closes it), placed by Floating UI so
// it stays on screen. The filter's options stay visible while reading.
function tipHtml(facet) {
  const values = facet.values || {};
  const rows = Object.entries(values).map(([v, text]) => `<dt>${esc((facet.labels && facet.labels[v]) || v)}</dt><dd>${esc(text)}</dd>`).join('');
  return `<h3 id="tip-${esc(facet.key)}-title">${esc(facet.title)}</h3><p>${esc(facet.about)}</p>${rows ? `<dl>${rows}</dl>` : ''}`;
}
function buildTips() {
  const all = [...FACETS, { key: 'price', title: 'Price', ...SETTINGS.price }];
  $('#tips').innerHTML = all.map(f => `<div id="tip-${esc(f.key)}" class=tip popover role=dialog aria-labelledby="tip-${esc(f.key)}-title">${tipHtml(f)}</div>`).join('');
  for (const tip of document.querySelectorAll('.tip')) tip.addEventListener('toggle', e => { if (e.newState === 'open') place(tip); });
}
function place(tip) {
  const button = document.querySelector(`[popovertarget="${tip.id}"]`);
  if (!button || !window.FloatingUIDOM) return;
  const { computePosition, offset, flip, shift } = window.FloatingUIDOM;
  computePosition(button, tip, { placement: 'right-start', strategy: 'fixed', middleware: [offset(8), flip(), shift({ padding: 8 })] })
    .then(({ x, y }) => Object.assign(tip.style, { left: `${x}px`, top: `${y}px` }));
}

// ---------------------------------------------------------------- address
// Filters live in the page address, so Back undoes a filter and a bookmark returns to it.
function toHash() {
  const p = new URLSearchParams();
  if (state.q) p.set('q', state.q);
  if (state.view !== 'sites') p.set('view', state.view);
  if (state.sort !== 'saved') p.set('sort', state.sort);
  if (state.currency !== SETTINGS.currency) p.set('currency', state.currency);
  for (const [k, vs] of Object.entries(state.filters)) for (const v of vs) p.append(k, v);
  for (const b of state.bands) p.append('price', b);
  if (state.min !== '') p.set('min', state.min);
  if (state.max !== '') p.set('max', state.max);
  if (state.shortlistOnly) p.set('shortlist', '1');
  if (state.showHidden) p.set('hidden', '1');
  return p.toString();
}
function fromHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  state.q = p.get('q') || '';
  state.view = p.get('view') === 'all' ? 'all' : 'sites';
  state.sort = p.get('sort') || 'saved';
  const cur = p.get('currency') || load(STORE_KEYS.currency, SETTINGS.currency);
  state.currency = RATES[cur] ? cur : SETTINGS.currency;
  state.filters = {};
  for (const f of FACETS) { const vs = p.getAll(f.key); if (vs.length) state.filters[f.key] = new Set(vs); }
  state.bands = new Set(p.getAll('price'));
  state.min = p.get('min') || '';
  state.max = p.get('max') || '';
  state.shortlistOnly = p.get('shortlist') === '1';
  state.showHidden = p.get('hidden') === '1';
}
function commit(push) {
  const hash = toHash();
  const url = hash ? `#${hash}` : location.pathname + location.search;
  if (hash !== location.hash.slice(1)) (push ? history.pushState : history.replaceState).call(history, null, '', url);
  render();
}

// ---------------------------------------------------------------- render
let focusKey = null;
function restoreFocus() {
  if (!focusKey) return;
  const el = document.querySelector(focusKey);
  if (el) el.focus();
  if (el && el.type === 'search') el.setSelectionRange(el.value.length, el.value.length); // keep typing where you were
  focusKey = null;
}
function render(more) {
  const result = run(true);
  const items = result.data.items;
  if (!more) renderFilters(result.data.aggregations, run(false).data.items);
  renderResults(items, more);
  const sites = new Set(items.map(f => f.site)).size;
  const shuffled = state.justShuffled ? 'Shuffled: ' : '';
  state.justShuffled = false;
  $('#count').textContent = `${shuffled}${items.length} of ${FINDS.length} finds, from ${sites} site${sites === 1 ? '' : 's'}`;
  $('#chips').innerHTML = chipsHtml();
  $('#q').value = state.q;
  $('#sort').value = state.sort;
  $('#currency').value = state.currency;
  $('#view-sites').setAttribute('aria-pressed', state.view === 'sites');
  $('#view-all').setAttribute('aria-pressed', state.view === 'all');
  $('#shortlist-only').setAttribute('aria-pressed', state.shortlistOnly);
  $('#shortlist-count').textContent = shortlist.size;
}

// ---------------------------------------------------------------- shortlist export
function shortlistRows() {
  const head = ['Title', 'Kind', 'Price on the page', `Price in ${state.currency}`, 'Site', 'Link', 'Your bookmark', 'Folder'];
  const rows = FINDS.filter(f => shortlist.has(f.key)).map(f => {
    const v = priceIn(f);
    return [f.title, f.kind, f.price, v === null ? '' : v.toFixed(2), f.site_name, f.link, String(f.saved_title).split(' | ')[0], f.folder];
  });
  return [head, ...rows];
}
function copyShortlist(button) {
  const text = shortlistRows().map(r => r.map(c => String(c ?? '').replace(/[\t\n]+/g, ' ')).join('\t')).join('\n');
  const done = () => { button.textContent = 'Copied. Paste into a sheet'; setTimeout(() => { button.textContent = 'Copy for Google Sheets'; }, 2500); };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, () => fallbackCopy(text, done));
  else fallbackCopy(text, done);
}
function fallbackCopy(text, done) {
  const area = Object.assign(document.createElement('textarea'), { value: text });
  document.body.append(area); area.select();
  try { document.execCommand('copy'); done(); } finally { area.remove(); }
}
function downloadShortlist() {
  const csv = shortlistRows().map(r => r.map(c => `"${String(c ?? '').replace(/"/g, '""')}"`).join(',')).join('\r\n');
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([csv], { type: 'text/csv' })), download: 'gift-shortlist.csv' });
  document.body.append(a); a.click(); a.remove();
}

// ---------------------------------------------------------------- events
function toggleIn(set, value) { if (set.has(value)) set.delete(value); else set.add(value); }
function onCardAction(button) {
  const key = button.closest('.card').dataset.key;
  if (button.dataset.act === 'star') { toggleIn(shortlist, key); save(STORE_KEYS.shortlist, [...shortlist]); }
  else { toggleIn(hidden, key); save(STORE_KEYS.hidden, [...hidden]); }
  render();
}
function clearAll() {
  Object.assign(state, { q: '', filters: {}, bands: new Set(), min: '', max: '', shortlistOnly: false });
  commit(true);
}
function onRemoveChip(b) {
  const what = b.dataset.remove;
  if (what === 'q') state.q = '';
  else if (what === 'facet') state.filters[b.dataset.facet].delete(b.dataset.value);
  else if (what === 'band') state.bands.delete(b.dataset.value);
  else if (what === 'min' || what === 'max') state[what] = '';
  else if (what === 'shortlist') state.shortlistOnly = false;
  commit(true);
}
function onClick(e) {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.act === 'star' || b.dataset.act === 'hide') onCardAction(b);
  else if (b.dataset.remove) onRemoveChip(b);
  else if (b.dataset.act === 'clear-all') clearAll();
  else if (b.dataset.act === 'copy') copyShortlist(b);
  else if (b.dataset.act === 'csv') downloadShortlist();
  else if (b.dataset.act === 'clear-shortlist' && confirm('Remove every find from your shortlist?')) { shortlist.clear(); save(STORE_KEYS.shortlist, []); render(); }
  else if (b.dataset.group) { toggleIn(state.expanded, b.dataset.group); render(true); }
  else if (b.dataset.toggle) { toggleIn(state.open, b.dataset.toggle); render(); }
  else if (b.dataset.branch) { toggleIn(state.branches, b.dataset.branch); focusKey = `button[data-branch="${CSS.escape(b.dataset.branch)}"]`; render(); }
  else if (b.dataset.all) { toggleIn(state.allValues, b.dataset.all); render(); }
  else if (b.dataset.clear) {
    if (b.dataset.clear === 'price') Object.assign(state, { bands: new Set(), min: '', max: '' }); else delete state.filters[b.dataset.clear];
    commit(true);
  }
}
function onChange(e) {
  const t = e.target;
  if (t.dataset.facet && t.type === 'checkbox') {
    const set = state.filters[t.dataset.facet] || (state.filters[t.dataset.facet] = new Set());
    if (FACETS.find(f => f.key === t.dataset.facet).tree) toggleTree(set, t.value); else toggleIn(set, t.value);
    focusKey = `input[data-facet="${CSS.escape(t.dataset.facet)}"][value="${CSS.escape(t.value)}"]`;
    commit(true);
  } else if (t.dataset.band) { toggleIn(state.bands, t.dataset.band); focusKey = `input[data-band="${t.dataset.band}"]`; commit(true); }
  else if (t.dataset.range) { state[t.dataset.range] = t.value; focusKey = `input[data-range="${t.dataset.range}"]`; commit(true); }
  else if ('showHidden' in t.dataset) { state.showHidden = t.checked; focusKey = 'input[data-show-hidden]'; commit(true); }
}
function onFilterBox(e) {
  const box = e.target;
  if (box.dataset.treeFind) { state.treeFind = box.value.trim(); focusKey = 'input[data-tree-find]'; render(); return; }
  if (!box.dataset.filterBox) return;
  state.allValues.add(box.dataset.filterBox);
  const term = box.value.toLowerCase();
  box.closest('fieldset').querySelectorAll('.opt').forEach(o => { (o.closest('.branch') || o).hidden = !o.textContent.toLowerCase().includes(term); });
}
// ---------------------------------------------------------------- top bar
// The top bar can be put away for more room; a small button brings it back.
// The choice is kept in this browser.
function setTopHidden(hide, moveFocus) {
  document.body.classList.toggle('top-hidden', hide);
  $('#show-top').hidden = !hide;
  save(STORE_KEYS.topHidden, hide);
  if (moveFocus) $(hide ? '#show-top' : '#hide-top').focus();
}

let typing = null;
function wire() {
  document.addEventListener('click', onClick);
  $('#filters').addEventListener('change', onChange);
  $('#filters').addEventListener('input', onFilterBox);
  $('#filters').addEventListener('toggle', e => { if (e.target.matches('.more-filters')) toggleIn(state.open, 'more'); }, true);
  $('#q').addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(() => { state.q = $('#q').value.trim(); commit(false); }, 200); });
  $('#sort').addEventListener('change', () => { state.sort = $('#sort').value; state.shuffle = null; commit(true); });
  $('#reshuffle').addEventListener('click', reshuffle);
  $('#currency').addEventListener('change', () => { state.currency = $('#currency').value; save(STORE_KEYS.currency, state.currency); Object.assign(state, { bands: new Set(), min: '', max: '' }); commit(true); });
  $('#view-sites').addEventListener('click', () => { state.view = 'sites'; commit(true); });
  $('#view-all').addEventListener('click', () => { state.view = 'all'; commit(true); });
  $('#shortlist-only').addEventListener('click', () => { state.shortlistOnly = !state.shortlistOnly; commit(true); });
  $('#more').addEventListener('click', () => render(true));
  $('#open-guide').addEventListener('click', () => $('#guide').showModal());
  $('#hide-top').addEventListener('click', () => setTopHidden(true, true));
  $('#show-top').addEventListener('click', () => setTopHidden(false, true));
  window.addEventListener('popstate', () => { fromHash(); render(); });
  document.addEventListener('keydown', e => {
    if (e.key === '/' && !/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName)) { e.preventDefault(); setTopHidden(false, false); $('#q').focus(); }
  });
}
function fillCurrencies() {
  let names = null;
  try { names = new Intl.DisplayNames(undefined, { type: 'currency' }); } catch (e) { /* codes only */ }
  $('#currency').innerHTML = Object.keys(RATES).sort().map(c => `<option value=${c}>${c}${names ? ` (${esc(names.of(c))})` : ''}</option>`).join('');
  $('#rates-note').textContent = `Exchange rates: ${SETTINGS.rates.source}, ${savedDate(SETTINGS.rates.date)}.`;
}

fillCurrencies();
buildTips();
setTopHidden(load(STORE_KEYS.topHidden, false) === true, false);
fromHash();
wire();
render();
