/* OCG Shop — winkelmandje (fase 1: lokaal, zonder Shopify).
 *
 * - Het mandje staat in localStorage ("ocg-cart-v1") als lijst van regels {p: product, v: ventiel, m: model, q: aantal}.
 *   Enkel id's: namen, foto's en prijzen komen uit de blok #shop-data van de pagina (in de taal van de pagina),
 *   zodat het mandje over pagina's en talen heen werkt.
 * - Staffel over ALLE Sjoepapkes in het mandje, gemengd: stukprijs volgens de hoogste trap die het aantal haalt
 *   (staffel = [vanaf, prijs per stuk]); elk dopje kost die stukprijs. Zo rekent Shopify (bedrag per stuk, 24/12).
 * - Verzending België: inbegrepen (kost 0 sinds 24/12); de regel kost/gratis_vanaf blijft bruikbaar.
 * - Afrekenen (fase 3): maakt via de Storefront API een Shopify-cart aan met de variant-id's uit #shop-data
 *   (sleutel "ventiel|model") en stuurt door naar de Shopify-checkout. Staffel, verzending en btw rekent Shopify zelf.
 *   Het cart-id blijft bewaard ("ocg-cart-sf"): is die cart bij een volgend bezoek weg (bestelling afgerond of
 *   verlopen), dan wordt het mandje geleegd.
 * - priceFor() moet gelijk lopen met tier_price() in _build/build.py.
 * - Ambassadeurspakketten (kind "pakket"): digitaal, geen ventiel, prijs per model (seats), niet in de staffel en
 *   zonder verzending; ze tellen wel mee voor gratis verzending (zoals Shopify). Enkel pakketten: geen verzendrij.
 */
(function () {
  'use strict';

  var KEY = 'ocg-cart-v1';
  var MAX_QTY = 99;

  // ---------------------------------------------------------------- rekenregels (zonder DOM, ook in Node te testen)
  // Stukprijs bij n dopjes: de hoogste trap die n haalt. Zelfde als unit_price() in build.py.
  function unitFor(n, staffel) {
    var best = staffel[0];
    for (var i = 0; i < staffel.length; i++) if (staffel[i][0] <= Math.max(n, 1) && staffel[i][0] >= best[0]) best = staffel[i];
    return best[1];
  }

  // Prijs voor n dopjes: n × stukprijs. Zelfde als tier_price() in build.py.
  function priceFor(n, staffel) { return n * unitFor(n, staffel); }

  function linePrice(l, p) { return p.prices && l.m && p.prices[l.m] != null ? p.prices[l.m] : p.price; }

  function totals(lines, products, staffel, verzending) {
    var count = 0, list = 0, pkt = 0, pktCount = 0;
    lines.forEach(function (l) {
      var p = products[l.p];
      if (!p) return;
      if (p.kind === 'pakket') { pktCount += l.q; pkt += l.q * linePrice(l, p); return; }
      count += l.q;
      list += l.q * p.price;
    });
    var sub = priceFor(count, staffel);
    // Gratis verzending op het hele bedrag, pakketten inbegrepen: zo rekent Shopify (getest 22/12, 1 dopje + Seats 50).
    var ship = count === 0 ? 0 : (sub + pkt >= verzending.gratis_vanaf ? 0 : verzending.kost);
    // count = Sjoepapkes (staffel, verzending); all = alles in het mandje (badge).
    return { count: count, pktCount: pktCount, all: count + pktCount, list: list, discount: list - sub, sub: sub,
             pkt: pkt, ship: ship, total: sub + ship + pkt };
  }

  // Volgende staffelstap: de eerstvolgende trap boven het huidige aantal (null als de laagste stukprijs al geldt).
  function nextStep(count, staffel) {
    if (count === 0) return null;
    var next = null;
    for (var i = 0; i < staffel.length; i++) if (staffel[i][0] > count && (!next || staffel[i][0] < next[0])) next = staffel[i];
    return next ? { k: next[0] - count, n: next[0], unit: next[1] } : null;
  }

  // Btw-nummer: Belgisch met controle (mod 97), anders een EU-vorm (landcode + 2 tot 12 tekens).
  // Enkel cijfers (ondernemingsnummer, 9 of 10 cijfers) wordt BE0123456789. Geeft het genormaliseerde nummer of null.
  function normVat(raw) {
    var s = String(raw || '').toUpperCase().replace(/[\s.\-\/]/g, '');
    if (/^\d{9,10}$/.test(s)) s = 'BE' + (s.length === 9 ? '0' + s : s);
    if (/^BE/.test(s)) {
      if (!/^BE[01]\d{9}$/.test(s)) return null;
      var n = parseInt(s.slice(2, 10), 10), check = parseInt(s.slice(10), 10);
      return 97 - (n % 97) === check ? s : null;
    }
    return /^[A-Z]{2}[0-9A-Z]{2,12}$/.test(s) ? s : null;
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { priceFor: priceFor, unitFor: unitFor, totals: totals, nextStep: nextStep, linePrice: linePrice, normVat: normVat };
    return;
  }

  // ---------------------------------------------------------------- pagina
  var dataEl = document.getElementById('shop-data');
  if (!dataEl) return;
  var D = JSON.parse(dataEl.textContent);
  var T = D.t;

  function money(cents) {
    var e = Math.floor(cents / 100), c = cents % 100;
    var num = e + (D.lang === 'en' ? '.' : ',') + (c < 10 ? '0' : '') + c;
    return D.lang === 'fr' ? num + '\u00a0€' : '€' + num;
  }
  function moneyShort(cents) {
    if (cents % 100) return money(cents);
    var e = String(cents / 100);
    return D.lang === 'fr' ? e + '\u00a0€' : '€' + e;
  }
  function unit(n) { return n === 1 ? T.unit1 : T.unitN; }
  function fill(tpl, vals) { return tpl.replace(/\{(\w+)\}/g, function (_, k) { return vals[k]; }); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // ---------------------------------------------------------------- voorraad
  // AV[variant-id] = { a: te koop, q: aantal op voorraad (null = onbekend of niet bijgehouden) }.
  // Eerst de stand van de build; liveStock() vraagt bij het laden de actuele stand aan Shopify.
  var AV = {};
  Object.keys(D.products).forEach(function (k) {
    var av = D.products[k].avail || {};
    Object.keys(av).forEach(function (id) { AV[id] = { a: av[id], q: null }; });
  });
  function vid(p, v, m) { return p && p.variants ? p.variants[(v || '') + '|' + (m || '')] : null; }
  function isOn(p, v, m) {
    var id = vid(p, v, m);
    if (!id) return false;
    var a = AV[id];
    return !a || a.a !== false;
  }
  // Is er van dit ventiel minstens één model te koop?
  function valveOn(p, v) {
    var ms = Object.keys(p.models || {});
    return ms.length ? ms.some(function (m) { return isOn(p, v, m); }) : isOn(p, v, '');
  }
  // Geen eigen bovengrens op de voorraad: wat op bestelling geprint wordt, mag in Shopify verder verkocht worden
  // (ook met een kleine voorraad). Is een variant echt beperkt, dan kort Shopify de regel in bij het afrekenen
  // en neemt het mandje dat aantal over (zie afrekenen).

  // ---------------------------------------------------------------- opslag
  function load() {
    var raw;
    try { raw = JSON.parse(localStorage.getItem(KEY) || '[]'); } catch (e) { raw = []; }
    if (!Array.isArray(raw)) return [];
    // Enkel geldige regels houden (een product of model kan intussen verdwenen zijn).
    return raw.filter(function (l) {
      var p = l && D.products[l.p];
      return p && (p.kind === 'pakket' ? !l.v : D.valves[l.v] && p.variants[l.v + '|' + (l.m || '')]) && (!l.m || p.models[l.m]) && l.q > 0;
    }).map(function (l) { return { p: l.p, v: l.v, m: l.m || '', q: Math.min(MAX_QTY, Math.floor(l.q)) }; });
  }
  function save(lines) {
    try { localStorage.setItem(KEY, JSON.stringify(lines)); } catch (e) { /* privévenster: mandje enkel voor deze pagina */ }
  }

  var lines = load();

  function add(p, v, m, q) {
    var hit = lines.filter(function (l) { return l.p === p && l.v === v && l.m === m; })[0];
    if (hit) hit.q = Math.min(MAX_QTY, hit.q + q);
    else lines.push({ p: p, v: v, m: m, q: Math.min(MAX_QTY, q) });
    save(lines);
    render();
  }
  function setQty(i, q) {
    if (q <= 0) lines.splice(i, 1);
    else lines[i].q = Math.min(MAX_QTY, q);
    save(lines);
    render();
  }

  // ---------------------------------------------------------------- lade
  var drawer = document.getElementById('cart');
  var shade = document.querySelector('.shade');
  var openers = document.querySelectorAll('[data-cart-open]');
  var $ = function (sel) { return drawer.querySelector(sel); };
  var lastFocus = null;

  function render() {
    var s = totals(lines, D.products, D.staffel, D.verzending);
    document.querySelectorAll('[data-cart-badge]').forEach(function (b) { b.textContent = s.all; });
    openers.forEach(function (b) { b.setAttribute('aria-label', T.cart + ' (' + s.all + ')'); });
    $('[data-cart-count]').textContent = s.all;

    var ul = $('[data-cart-lines]');
    ul.textContent = '';
    lines.forEach(function (l, i) {
      var p = D.products[l.p], v = D.valves[l.v];
      var li = el('li', 'cart-line');
      var img = el('img');
      img.src = p.img; img.alt = ''; img.width = 68; img.height = 68;
      li.appendChild(img);

      var info = el('div');
      var a = el('a', 'cart-name', p.name);
      a.href = p.url;
      info.appendChild(a);
      var meta = el('span', 'cart-meta');
      if (p.kind === 'pakket') {
        meta.appendChild(document.createTextNode((l.q > 1 ? l.q + ' × ' : '') + (l.m ? p.models[l.m] : p.sub)));
      } else {
        meta.appendChild(document.createTextNode(l.q + ' ' + unit(l.q) + ' · ' + (l.m ? p.models[l.m] + ' · ' : '')));
        var tag = el('i', 'vtag');
        tag.style.setProperty('--c', v.color);
        meta.appendChild(tag);
        meta.appendChild(document.createTextNode(v.name));
      }
      info.appendChild(meta);

      var ctl = el('div', 'cart-ctl');
      var minus = el('button', 'cart-step', '−');
      minus.type = 'button';
      minus.setAttribute('aria-label', T.less + ': ' + p.name);
      minus.setAttribute('data-role', 'minus');
      minus.addEventListener('click', function () { setQty(i, l.q - 1); focusLine(i, 'minus'); });
      var qn = el('span', 'cart-q', String(l.q));
      qn.setAttribute('aria-hidden', 'true');
      var plus = el('button', 'cart-step', '+');
      plus.type = 'button';
      plus.setAttribute('aria-label', T.more + ': ' + p.name);
      plus.setAttribute('data-role', 'plus');
      plus.addEventListener('click', function () { setQty(i, l.q + 1); focusLine(i, 'plus'); });
      var rm = el('button', 'cart-rm', T.remove);
      rm.type = 'button';
      rm.setAttribute('aria-label', T.remove + ': ' + p.name);
      rm.setAttribute('data-role', 'rm');
      rm.addEventListener('click', function () { setQty(i, 0); focusLine(i, 'rm'); });
      ctl.appendChild(minus); ctl.appendChild(qn); ctl.appendChild(plus); ctl.appendChild(rm);
      info.appendChild(ctl);
      li.appendChild(info);

      li.appendChild(el('b', 'cart-price', money(l.q * linePrice(l, p))));
      ul.appendChild(li);
    });

    var empty = s.all === 0;
    $('[data-cart-empty]').hidden = !empty;
    $('[data-cart-foot]').hidden = empty;

    var hint = $('[data-cart-hint]');
    var step = nextStep(s.count, D.staffel);
    $('[data-cart-pkt]').hidden = s.pktCount === 0;
    $('[data-cart-consent-row]').hidden = s.pktCount === 0;
    $('[data-cart-ship-row]').hidden = s.count === 0;
    $('[data-cart-ship-eu]').hidden = s.count === 0;
    if (s.count === 0) hint.hidden = true;
    else {
      hint.hidden = false;
      if (step) {
        hint.textContent = fill(T.hint, { k: step.k, unit: unit(step.k), p: moneyShort(step.unit), n: step.n }) + '.';
      } else {
        hint.textContent = D.bigOrder && s.count > D.bigOrder ? fill(T.big_order, { n: D.bigOrder })
          : fill(T.hint_best, { p: moneyShort(unitFor(s.count, D.staffel)) });
      }
    }

    $('[data-cart-discount-row]').hidden = s.discount <= 0;
    $('[data-cart-discount]').textContent = '−' + money(s.discount);
    $('[data-cart-ship]').textContent = s.ship ? money(s.ship) : T.free;
    $('[data-cart-total]').textContent = money(s.total);
  }

  // Na een wijziging in de lijst: de focus op een zinnige plaats houden.
  function focusLine(i, role) {
    var items = drawer.querySelectorAll('.cart-line');
    var line = items[i] || items[i - 1];
    var target = line ? line.querySelector('[data-role="' + role + '"]') : null;
    (target || drawer.querySelector('.drawer-x')).focus();
  }

  function focusables() {
    return Array.prototype.filter.call(
      drawer.querySelectorAll('a[href], button:not([disabled]), input:not([disabled])'),
      function (e) { return e.offsetParent !== null; });
  }

  function open() {
    if (!drawer.hidden) return;
    lastFocus = document.activeElement;
    $('[data-cart-msg]').textContent = stockNote;  // melding van de voorraadcheck blijft staan tot het mandje open was
    stockNote = '';
    drawer.hidden = false;
    shade.hidden = false;
    document.documentElement.classList.add('cart-open');
    openers.forEach(function (b) { b.setAttribute('aria-expanded', 'true'); });
    drawer.querySelector('.drawer-x').focus();
  }
  function close() {
    if (drawer.hidden) return;
    drawer.hidden = true;
    shade.hidden = true;
    document.documentElement.classList.remove('cart-open');
    openers.forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
    var back = lastFocus && document.contains(lastFocus) ? lastFocus : openers[0];
    if (back) back.focus();
  }

  openers.forEach(function (b) { b.addEventListener('click', open); });
  document.querySelectorAll('[data-cart-close]').forEach(function (b) { b.addEventListener('click', close); });
  document.addEventListener('keydown', function (e) {
    if (drawer.hidden) return;
    if (e.key === 'Escape') { e.preventDefault(); close(); return; }
    if (e.key === 'Tab') {
      // Focus binnen de lade houden zolang ze open is.
      var f = focusables();
      if (!f.length) return;
      var first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      else if (!drawer.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
    }
  });
  // ---------------------------------------------------------------- live voorraad uit Shopify
  var onStock = [];
  var stockNote = '';  // pagina's haken hier in (productpagina, shopkaarten)
  // Regels die niet (meer) te koop zijn eruit; accepted (variant-id → aantal, van Shopify bij het afrekenen)
  // zet te grote aantallen terug op wat Shopify aanvaardt. Geeft de melding terug.
  function prune(accepted) {
    var notes = [];
    lines = lines.filter(function (l) {
      var p = D.products[l.p];
      var name = p.name + (l.m && p.models[l.m] ? ' ' + p.models[l.m] : '');
      var id = vid(p, l.v, l.m), ok = accepted ? accepted[id] || 0 : null;
      if (!isOn(p, l.v, l.m) || ok === 0) { notes.push(fill(T.cart_gone, { p: name })); return false; }
      if (ok != null && ok < l.q) { l.q = ok; notes.push(fill(T.stock_max, { p: name, n: ok })); }
      return true;
    });
    save(lines);
    render();
    return notes.join(' ');
  }
  function liveStock(accepted) {
    var ids = Object.keys(AV);
    if (!D.sf || !ids.length) return Promise.resolve(false);
    var q = 'query($ids: [ID!]!) { nodes(ids: $ids) { ... on ProductVariant { id availableForSale quantityAvailable } } }';
    var parts = [];
    for (var i = 0; i < ids.length; i += 100) {
      parts.push(sf(q, { ids: ids.slice(i, i + 100).map(function (id) { return 'gid://shopify/ProductVariant/' + id; }) }));
    }
    return Promise.all(parts).then(function (res) {
      res.forEach(function (r) {
        ((r && r.data && r.data.nodes) || []).forEach(function (n) {
          if (!n || !n.id) return;
          AV[n.id.split('/').pop()] = { a: !!n.availableForSale, q: typeof n.quantityAvailable === 'number' ? n.quantityAvailable : null };
        });
      });
      var note = prune(accepted);
      if (note) { stockNote = note; $('[data-cart-msg]').textContent = note; }
      onStock.forEach(function (f) { f(); });
      return true;
    }).catch(function () { return false; /* geen verbinding: de stand van de build blijft gelden */ });
  }

  // ---------------------------------------------------------------- afrekenen via Shopify
  var SF_KEY = 'ocg-cart-sf';
  function sf(query, variables) {
    return fetch(D.sf.url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Shopify-Storefront-Access-Token': D.sf.token },
      body: JSON.stringify({ query: query, variables: variables })
    }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
  }
  function cartInput() {
    var out = [];
    lines.forEach(function (l) {
      var p = D.products[l.p];
      var id = p.variants && p.variants[(l.v || '') + '|' + (l.m || '')];
      if (!id) throw new Error('geen variant voor ' + l.p);
      var attrs = p.modelAttr && l.m ? [{ key: 'Model', value: p.models[l.m] }] : [];
      out.push({ merchandiseId: 'gid://shopify/ProductVariant/' + id, quantity: l.q, attributes: attrs });
    });
    var attrs = [];
    // Bedrijf of club: het btw-nummer gaat mee als eigenschap van de bestelling. Shopify toont zijn eigen veld enkel
    // bij een leveradres, dus niet bij een bestelling met enkel pakketcodes; daarom staat het hier, voor elke bestelling.
    var biz = $('[data-cart-biz]');
    if (biz && biz.checked) {
      var vat = $('[data-cart-vat]').value.trim();
      if (vat) {
        var ok = normVat(vat);
        if (!ok) throw new Error('vat');
        attrs.push({ key: 'Btw-nummer', value: ok });
      }
    }
    // Pakketcodes: geen herroeping na levering, dus eerst een uitdrukkelijk akkoord (zie voorwaarden, deel C).
    var hasPkt = lines.some(function (l) { return D.products[l.p].kind === 'pakket'; });
    if (hasPkt) {
      if (!$('[data-cart-consent]').checked) throw new Error('consent');
      attrs.push({ key: 'Akkoord onmiddellijke levering pakketcodes',
                   value: 'ja, afstand van herroepingsrecht · ' + new Date().toISOString() });
    }
    return { lines: out, buyerIdentity: { countryCode: 'BE' }, attributes: attrs };
  }
  var CART_CREATE = 'mutation($input: CartInput!, $lang: LanguageCode!) @inContext(country: BE, language: $lang) ' +
    '{ cartCreate(input: $input) { cart { id checkoutUrl totalQuantity lines(first: 100) { nodes { quantity merchandise { ... on ProductVariant { id } } } } } userErrors { field message } warnings { code } } }';
  $('[data-cart-checkout]').addEventListener('click', function () {
    var btn = this, msg = $('[data-cart-msg]');
    if (!D.sf || !lines.length) { msg.textContent = T.checkout_soon; return; }
    var input;
    try { input = cartInput(); } catch (e) {
      msg.textContent = e.message === 'vat' ? T.vat_err : e.message === 'consent' ? T.consent_err : T.checkout_err;
      if (e.message === 'vat') $('[data-cart-vat]').focus();
      if (e.message === 'consent') $('[data-cart-consent]').focus();
      return;
    }
    btn.disabled = true;
    msg.textContent = T.checkout_busy;
    sf(CART_CREATE, { input: input, lang: D.lang.toUpperCase() }).then(function (res) {
      var c = res && res.data && res.data.cartCreate;
      if (!c || !c.cart || (c.userErrors && c.userErrors.length)) throw new Error('cartCreate');
      var want = input.lines.reduce(function (n, l) { return n + l.quantity; }, 0);
      if (c.cart.totalQuantity !== want || (c.warnings && c.warnings.length)) {
        // Shopify heeft regels ingekort of geschrapt (voorraad): die aantallen overnemen, klant laten kijken.
        var accepted = {};
        ((c.cart.lines && c.cart.lines.nodes) || []).forEach(function (n) {
          var id = n.merchandise && n.merchandise.id ? n.merchandise.id.split('/').pop() : null;
          if (id) accepted[id] = (accepted[id] || 0) + n.quantity;
        });
        return liveStock(accepted).then(function () {
          btn.disabled = false;
          if (!msg.textContent || msg.textContent === T.checkout_busy) msg.textContent = T.checkout_err;
        });
      }
      try { localStorage.setItem(SF_KEY, c.cart.id); } catch (e) { /* privévenster */ }
      window.location.href = c.cart.checkoutUrl;
    }).catch(function () {
      btn.disabled = false;
      msg.textContent = T.checkout_err;
    });
  });
  // Bedrijf of club: veld voor het btw-nummer tonen.
  $('[data-cart-biz]').addEventListener('change', function () {
    $('[data-cart-vat-row]').hidden = !this.checked;
    if (this.checked) $('[data-cart-vat]').focus();
  });
  $('[data-cart-vat]').addEventListener('blur', function () {
    var ok = normVat(this.value);
    if (ok) this.value = ok;
  });
  // Het akkoord voor pakketcodes is telkens een eigen handeling: nooit vooraf aangevinkt, ook niet als de browser het
  // vakje terugzet (herladen, of terug uit de checkout via de bfcache).
  function resetConsent() { var c = $('[data-cart-consent]'); if (c) c.checked = false; }
  resetConsent();
  window.addEventListener('pageshow', resetConsent);
  $('[data-cart-consent]').addEventListener('change', function () {
    if (this.checked && $('[data-cart-msg]').textContent === T.consent_err) $('[data-cart-msg]').textContent = '';
  });
  // Terug van de checkout: bestaat de Shopify-cart niet meer, dan is de bestelling afgerond (of de cart verlopen).
  (function () {
    var id;
    try { id = localStorage.getItem(SF_KEY); } catch (e) { return; }
    if (!id || !D.sf) return;
    sf('query($id: ID!) { cart(id: $id) { id } }', { id: id }).then(function (res) {
      if (res && res.data && res.data.cart === null) {
        try { localStorage.removeItem(SF_KEY); } catch (e) { /* niets */ }
        lines = [];
        save(lines);
        render();
      }
    }).catch(function () { /* geen verbinding: mandje laten staan */ });
  })();
  // Terug met de knop "vorige" (pagina uit de cache): knop weer bruikbaar maken.
  window.addEventListener('pageshow', function (e) {
    if (e.persisted) { $('[data-cart-checkout]').disabled = false; $('[data-cart-msg]').textContent = ''; }
  });
  // Ander tabblad wijzigde het mandje: bijwerken.
  window.addEventListener('storage', function (e) { if (e.key === KEY) { lines = load(); render(); } });

  // ---------------------------------------------------------------- productpagina
  var form = document.querySelector('.buy-form');
  if (form) {
    var qty = form.querySelector('input[name="qty"]');
    var main = document.querySelector('[data-pdp-main]');
    var modelName = form.querySelector('[data-model-name]');

    var P = D.products[form.getAttribute('data-product')];
    var curMax = MAX_QTY;
    function clampQty(n) { n = parseInt(n, 10); return isNaN(n) ? 1 : Math.max(1, Math.min(curMax, n)); }
    // Voorraad op de pagina tonen: ventielen en modellen zonder voorraad grijs, koopknop uit,
    // en een "laat me weten"-mail voor wat er (nog) niet is. Draait bij het laden, na de live check en bij elke keuze.
    function refreshPdp() {
      if (!P || form.hasAttribute('data-closed')) return;
      var vRadios = [].slice.call(form.querySelectorAll('input[name="valve"]'));
      vRadios.forEach(function (r) {
        var on = valveOn(P, r.value), sub = r.parentNode.querySelector('[data-sub]');
        r.disabled = !on;
        r.parentNode.classList.toggle('off', !on);
        if (sub) sub.textContent = on ? sub.getAttribute('data-sub') : T.valve_off;
      });
      var vSel = form.querySelector('input[name="valve"]:checked');
      if ((!vSel || vSel.disabled) && vRadios.length) {
        var first = vRadios.filter(function (r) { return !r.disabled; })[0];
        vRadios.forEach(function (r) { r.checked = r === first; });
        vSel = first || null;
        syncOn('valve');
      }
      var v = vSel ? vSel.value : (vRadios[0] ? vRadios[0].value : '');
      form.querySelectorAll('input[name="model"]').forEach(function (r) {
        // Enkel per model doorstrepen als het ventiel zelf te koop is; anders zegt het ventiel het al.
        r.parentNode.classList.toggle('off', valveOn(P, v) && !isOn(P, v, r.value));
      });
      var mSel = form.querySelector('input[name="model"]:checked');
      var m = mSel ? mSel.value : '';
      var ok = (!vRadios.length || !!vSel) && isOn(P, v, m);
      var btn = form.querySelector('[data-add]');
      if (btn) btn.disabled = !ok;
      curMax = MAX_QTY;
      var box = form.querySelector('[data-notify]');
      if (!box) return;
      box.textContent = '';
      if (ok) return;
      var vName = (D.valves[v] || {}).name || '';
      var mName = m && P.models[m] ? P.models[m] : '';
      var mCap = mName ? mName.charAt(0).toUpperCase() + mName.slice(1) : '';
      var modelLevel = valveOn(P, v) && mName;
      var pName = form.getAttribute('data-name') || P.name;
      var who = modelLevel ? pName + ' ' + mName : pName;
      var body = fill(T.notify_body, { p: who, v: vName }) + (P.label ? '\n\n' + P.label + ': ' + (modelLevel ? mName : '') : '');
      var a = el('a', '', T.notify_go);
      a.href = 'mailto:' + D.mail + '?subject=' + encodeURIComponent(fill(T.notify_subj, { p: who, v: vName })) + '&body=' + encodeURIComponent(body);
      var para = el('p', 'notify', (modelLevel ? fill(T.notify_model, { m: mCap }) : fill(T.notify_txt, { v: vName })) + ' ');
      para.appendChild(a);
      box.appendChild(para);
    }
    onStock.push(refreshPdp);
    // .on volgt de gekozen radio (voor browsers zonder :has()).
    function syncOn(name) {
      form.querySelectorAll('input[name="' + name + '"]').forEach(function (r) { r.parentNode.classList.toggle('on', r.checked); });
    }
    function syncPack() {
      var n = clampQty(qty.value);
      form.querySelectorAll('input[name="pack"]').forEach(function (r) { r.checked = parseInt(r.value, 10) === n; });
      syncOn('pack');
      showTotal();
    }
    // Prijs voor het gekozen aantal; zitten er al Sjoepapkes in het mandje, dan ook het totaal samen (staffel telt gemengd).
    var totEl = form.querySelector('[data-qty-total]');
    function showTotal() {
      if (!totEl || !P || P.kind === 'pakket') return;
      var n = clampQty(qty.value);
      var txt = fill(T.qty_total, { n: n, unit: unit(n), p: money(priceFor(n, D.staffel)), u: moneyShort(unitFor(n, D.staffel)) });
      var c = totals(lines, D.products, D.staffel, D.verzending).count;
      if (c > 0) txt += ' ' + fill(T.qty_cart, { c: c, n: c + n, p: money(priceFor(c + n, D.staffel)) });
      if (D.bigOrder && c + n > D.bigOrder) txt += ' ' + fill(T.big_order, { n: D.bigOrder });
      totEl.textContent = txt;
    }
    onStock.push(showTotal);
    function showPhoto(src) {
      if (!src || !main) return;
      main.src = src;
      document.querySelectorAll('.thumb').forEach(function (t) {
        var on = t.getAttribute('data-src') === src;
        t.classList.toggle('on', on);
        t.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    }

    form.addEventListener('change', function (e) {
      var t = e.target;
      if (t.name === 'pack') { qty.value = t.value; syncOn('pack'); showTotal(); }
      if (t.name === 'valve') { syncOn('valve'); refreshPdp(); }
      if (t.name === 'model') {
        syncOn('model');
        if (modelName) modelName.textContent = t.getAttribute('data-name');
        showPhoto(t.getAttribute('data-src'));
        refreshPdp();
      }
      if (t.name === 'qty') { qty.value = clampQty(qty.value); syncPack(); }
    });
    qty.addEventListener('input', showTotal);
    form.querySelectorAll('[data-step]').forEach(function (b) {
      b.addEventListener('click', function () {
        qty.value = clampQty(clampQty(qty.value) + parseInt(b.getAttribute('data-step'), 10));
        syncPack();
      });
    });
    document.querySelectorAll('.thumb').forEach(function (t) {
      t.addEventListener('click', function () { showPhoto(t.getAttribute('data-src')); });
    });
    form.addEventListener('submit', function (e) {
      if (form.hasAttribute('data-closed')) { e.preventDefault(); return; }
      e.preventDefault();
      var v = form.querySelector('input[name="valve"]:checked');
      var m = form.querySelector('input[name="model"]:checked');
      var b = form.querySelector('[data-add]');
      if (b && b.disabled) return;
      add(form.getAttribute('data-product'), v ? v.value : '', m ? m.value : '', clampQty(qty.value));
      showTotal();
      open();
    });
  }

  // ---------------------------------------------------------------- shoppagina: filter Alles / Sjoepapkes / Merchandise
  var chips = document.querySelectorAll('.chip[data-filter]');
  chips.forEach(function (c) {
    c.addEventListener('click', function () {
      var f = c.getAttribute('data-filter');
      chips.forEach(function (o) {
        var on = o === c;
        o.classList.toggle('on', on);
        o.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      document.querySelectorAll('[data-cat]').forEach(function (s) { s.hidden = f !== 'all' && s.getAttribute('data-cat') !== f; });
    });
  });

  // ---------------------------------------------------------------- shopkaarten: ventielen en "niet beschikbaar" volgen de voorraad
  function refreshCards() {
    document.querySelectorAll('[data-card]').forEach(function (card) {
      var P = D.products[card.getAttribute('data-card')];
      if (!P) return;
      var any = false;
      card.querySelectorAll('.vt[data-v]').forEach(function (c) {
        var on = valveOn(P, c.getAttribute('data-v'));
        any = any || on;
        c.classList.toggle('off', !on);
        var sr = c.querySelector('.sr-only');
        if (on) { c.removeAttribute('title'); if (sr) sr.remove(); }
        else if (!sr) { c.title = T.valve_off; c.appendChild(el('span', 'sr-only', ' (' + T.valve_off + ')')); }
      });
      var tag = card.querySelector('[data-none]');
      if (tag) tag.hidden = any;
      var plus = card.querySelector('.add');
      if (plus && tag) plus.hidden = !any;
    });
  }
  onStock.push(refreshCards);

  render();
  onStock.forEach(function (f) { f(); });
  liveStock();
})();
