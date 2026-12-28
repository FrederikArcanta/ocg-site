#!/usr/bin/env python3
"""Bouwt de OCG-site (home, shop, productpagina's, support, clubs, nieuw) in NL, EN en FR.

Gebruik:  python3 _build/build.py   (vanuit de map ocg-site)

- Output: gewone statische HTML in de root van ocg-site. Geen afhankelijkheden, relatieve links:
  de site werkt op GitHub Pages, op elke andere host, of als bestanden die je ergens oplaadt.
- De map _build wordt door GitHub Pages (Jekyll) niet gepubliceerd.
- privacy.html en privacy-en.html: hun URL's staan in de App Store-listing en blijven ongewijzigd. De tekst staat in
  _build/legal/privacy.<nl|en>.html (de goedgekeurde versie, enkel de inhoud); dit script zet ze sinds 26/12 in het
  sitesjabloon (menu, footer). Geen FR-versie: de taalkeuze op die pagina toont enkel NL en EN.
- Teksten pas je hieronder aan in T (per taal), daarna opnieuw draaien.
- Shop: producten, prijzen en staffel staan in _build/products.json; het winkelmandje is shop.js (extern script).
"""
import datetime
import hashlib
import html
import json
import os
import re
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIL = "info@opencyclinggroup.com"
LANGS = ["nl", "en", "fr"]
SUFFIX = {"nl": "", "en": "-en", "fr": "-fr"}
# Er is (nog) geen Franse privacyverklaring; FR verwijst naar de Engelse.
PRIVACY = {"nl": "privacy.html", "en": "privacy-en.html", "fr": "privacy-en.html"}
# Anker van "account verwijderen" op support (Play Console vraagt een weblink om je account te laten verwijderen).
ANCHOR_DELETE = {"nl": "account-verwijderen", "en": "delete-account", "fr": "supprimer-compte"}


def asset_version(name):
    """Korte hash van een bestand (site.css, shop.js): verandert het bestand, dan verandert de URL (?v=...),
    zodat browsers geen oude CSS of JS uit hun cache combineren met nieuwe HTML."""
    with open(os.path.join(ROOT, name), "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:8]


# Productbestand van de shop: teksten, foto's, staffel. Prijzen en variant-id's komen uit Shopify (shopify.json).
with open(os.path.join(ROOT, "_build", "products.json"), encoding="utf-8") as f:
    SHOP = json.load(f)
# Ambassadeurspakketten: digitaal (pakketcode per mail), geen verzending, niet in de staffel.
PAKKETTEN = SHOP.get("pakketten", [])
# Verkoop per onderdeel (products.json › verkoop). Dicht = te zien, met "binnenkort", zonder mandje of koopknop.
VERKOOP = SHOP.get("verkoop", {})
OPEN_SJ = bool(VERKOOP.get("sjoepapkes", True))
OPEN_PK = bool(VERKOOP.get("pakketten", True))
OPEN_ANY = OPEN_SJ or OPEN_PK
VALVES = SHOP["ventielen"]

# Shopify (fase 3): prijzen en variant-id's komen uit _build/shopify.json (python3 _build/shopify_sync.py).
with open(os.path.join(ROOT, "_build", "shopify.json"), encoding="utf-8") as f:
    SHOPIFY = json.load(f)


def _norm(x):
    return "".join(str(x).lower().split()).replace("\u202f", "")


def img_src(f):
    """Foto uit Shopify (volledige URL op cdn.shopify.com) of eigen foto in assets/img/."""
    return f if f.startswith("https://") else "assets/img/" + f


def catalog_products():
    """Sjoepapkes = de producten in de Shopify-collectie (products.json › producten.collectie), in de volgorde
    van die collectie (handmatig te slepen in Shopify). Alles komt uit Shopify: naam, korte tekst (productveld
    'Korte tekst'), beschrijving, foto's, de optie Ventiel en één optie voor het model (kleur, model ...),
    met per model de variantfoto. products.json voegt enkel site-dingen toe (kaart_pos) en de extra kaarten
    zonder Shopify-product (op maat)."""
    cfg = SHOP["producten"]
    col = SHOPIFY["collections"].get(cfg["collectie"])
    if not col:
        raise SystemExit(f"Shopify heeft geen collectie '{cfg['collectie']}'")
    out = []
    for h in col["products"]:
        c = SHOPIFY["catalog"].get(h)
        if not c:
            continue  # in de collectie, maar niet gepubliceerd op het kanaal van de site
        if not c["images"]:
            raise SystemExit(f"Shopify-product '{h}' heeft geen foto")
        variants = SHOPIFY["products"][h]
        opts = [o for o in c["options"] if o["name"]["nl"] != "Ventiel"]
        if len(opts) == len(c["options"]):
            raise SystemExit(f"Shopify-product '{h}' heeft geen optie 'Ventiel'")
        if len(opts) > 1:
            raise SystemExit(f"Shopify-product '{h}' heeft meer dan één optie naast Ventiel: {[o['name']['nl'] for o in opts]}")
        by_id = {im["id"]: im["url"] for im in c["images"]}
        p = {"id": h, "pagina": "shop-" + h, "collectie": cfg["collectie"],
             "prijs": min(v["cents"] for v in variants),
             "naam": c["title"], "kort": c["kort"], "lang": c["description"],
             "fotos": [im["url"] for im in c["images"]], "modellen": []}
        # Variantfoto's (per kleur/model) staan al als keuzevakje; de miniaturen tonen de eerste foto + de andere foto's.
        vimg = {v.get("image") for v in variants}
        p["thumbs"] = [im["url"] for k, im in enumerate(c["images"]) if k == 0 or im["id"] not in vimg]
        if opts:
            o = opts[0]
            p["model_label"] = o["name"]
            for val in o["values"]:
                foto = next((by_id[v["image"]] for v in variants
                             if v["options"].get(o["name"]["nl"]) == val["nl"] and v.get("image") in by_id), None)
                p["modellen"].append({"id": _norm(val["nl"]), "naam": val, "foto": foto or p["fotos"][0]})
        p.update(cfg.get("site", {}).get(h, {}))
        out.append(p)
    if not out:
        # Liever niets publiceren dan een shop zonder Sjoepapkes (bv. als Shopify even iets geks teruggeeft).
        raise SystemExit(f"De collectie '{cfg['collectie']}' heeft geen producten op het kanaal van de site")
    return out + cfg.get("extra", [])


def shopify_link(p, with_valves):
    """Koppelt een product van de site aan zijn Shopify-varianten.

    Sleutel "ventiel|model" -> variant-id. Ventiel = optie "Ventiel" in Shopify; model = een andere optie
    waarvan de waarde gelijk is aan het model-id (rood, 100 ...). Heeft Shopify geen optie voor het model
    (koerstruitje: model 1/2), dan gaat het model als regelkenmerk mee (modelAttr).
    Prijzen worden overschreven met die van Shopify. Ontbreekt een combinatie, dan stopt de build."""
    variants = SHOPIFY["products"].get(p["id"])
    if not variants:
        raise SystemExit(f"Shopify heeft geen product met handle '{p['id']}'")
    # Enkel de ventielen die het product in Shopify heeft (koerstruitje: enkel Presta).
    valves = [v["id"] for v in VALVES if any(_norm(x["options"].get("Ventiel", "")) == v["id"] for x in variants)] if with_valves else [""]
    if with_valves and not valves:
        raise SystemExit(f"Shopify-product '{p['id']}' heeft geen ventiel-varianten")
    models = p.get("modellen", [])
    opt_names = {n for v in variants for n in v["options"]}
    model_opts = opt_names - {"Ventiel", "Pakket", "Title"}
    model_attr = bool(models and not model_opts)
    priced_models = bool(models) and not model_attr
    link = {}
    for vid in valves:
        for m in (models or [None]):
            mid = m["id"] if m else ""
            hit = [v for v in variants
                   if (not vid or _norm(v["options"].get("Ventiel", "")) == vid)
                   and (not mid or model_attr or any(_norm(v["options"].get(o, "")) == _norm(mid) for o in model_opts))]
            if len(hit) != 1:
                raise SystemExit(f"Geen eenduidige Shopify-variant voor {p['id']} ventiel={vid or '-'} model={mid or '-'}: {len(hit)}")
            link[f"{vid}|{mid}"] = hit[0]["id"]
            cents = hit[0]["cents"]
            if priced_models and "prijs" in m:
                if m["prijs"] != cents:
                    print(f"  prijs uit Shopify: {p['id']} {mid}: {m['prijs']} -> {cents}")
                m["prijs"] = cents
            elif p.get("prijs") != cents:
                print(f"  prijs uit Shopify: {p['id']}: {p.get('prijs')} -> {cents}")
                p["prijs"] = cents
    p["_variants"] = link
    # Beschikbaarheid bij de build: enkel terugval. shop.js vraagt bij het laden de actuele stand aan Shopify.
    p["_avail"] = {str(v["id"]): bool(v["available"]) for v in variants if v["id"] in link.values()}
    p["_model_attr"] = model_attr
    p["_valves"] = [v for v in valves if v]
    # Ventiel "bevroren": geen enkele variant met dat ventiel is te koop in Shopify (niet op voorraad, verkoop stopt).
    # Weer te koop zetten in Shopify + shopify_sync.py + build maakt de knop opnieuw actief.
    p["_valves_off"] = [vid for vid in valves if vid and not any(
        v["available"] for v in variants if _norm(v["options"].get("Ventiel", "")) == vid)]


PRODUCTS = catalog_products()
for _p in PRODUCTS:
    if not _p.get("op_maat"):
        shopify_link(_p, True)
for _p in PAKKETTEN:
    shopify_link(_p, False)


def money(cents, lang, short=False):
    """Bedrag in eurocent → tekst per taal: €7,50 (nl) · €7.50 (en) · 7,50 € (fr). short: €10 i.p.v. €10,00."""
    e, c = divmod(cents, 100)
    num = str(e) if short and c == 0 else f"{e}{'.' if lang == 'en' else ','}{c:02d}"
    return f"{num}\u00a0€" if lang == "fr" else f"€{num}"


def unit_price(n):
    """Stukprijs (eurocent) bij n Sjoepapkes: de hoogste trap uit staffel die n haalt. Gelijk aan unitFor() in shop.js."""
    return max((q, c) for q, c in SHOP["staffel"] if q <= max(n, 1))[1]


def tier_price(n):
    """Prijs (eurocent) voor n Sjoepapkes, gemengd: n × stukprijs van de trap. Zo rekent Shopify (bedrag per stuk, 24/12).
    Moet gelijk lopen met priceFor() in shop.js."""
    return n * unit_price(n)


# Klantaccount bij Shopify (nieuwe klantaccounts): stuurt door naar shopify.com/…/account in de taal van de bezoeker.
ACCOUNT_URL = "https://shop.opencyclinggroup.com/account"


def account_url(lang):
    """Shopify-klantaccount in de taal van de pagina (/fr/account, /en/account; nl is de standaardtaal van de winkel)."""
    return ACCOUNT_URL if lang == "nl" else ACCOUNT_URL.replace("/account", f"/{lang}/account")


def page_file(page, lang):
    return f"{page}{SUFFIX[lang]}.html"


def page_langs(page):
    """Talen waarin een pagina bestaat: de privacyverklaring enkel in NL en EN."""
    return ["nl", "en"] if page == "privacy" else LANGS


def lang_href(page, lang):
    return PRIVACY[lang] if page == "privacy" else page_file(page, lang)


ICON = {
    "user": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>',
    "lock": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>',
    "key": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/></svg>',
    "route": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/></svg>',
    "shield": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
    "users": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
    "chat": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
    "cal": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>',
    "cloud": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z"/></svg>',
    "mail": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="m2 7 10 6 10-6"/></svg>',
    "arrow": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="M12 5l7 7-7 7"/></svg>',
    # shop
    "bag": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 7h12l-1 13H7L6 7z"/><path d="M9 7a3 3 0 0 1 6 0"/></svg>',
    "plus": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
    "building": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 21h18"/><path d="M5 21V7l7-4 7 4v14"/><path d="M9 21v-6h6v6"/></svg>',
}

# ------------------------------------------------------------------ TEKSTEN
T = {
"nl": dict(
    html_lang="nl", title="OCG — Open Cycling Group · samen fietsen, zonder gedoe",
    desc="OCG is een app om samen te fietsen: ritten vinden en plannen, clubs en teams, de kalender met toertochten en het weer langs je route.",
    nav_how="Hoe het werkt", nav_together="Samen", nav_org="Organisatoren", nav_plans="Niveaus", nav_goodies="Shop", nav_support="Support",
    soon="Nu in de App Store en op Google Play", store_pre="Binnenkort in de", store_live="Download in de", store_live_android="Ontdek het op", store_pre_android="Binnenkort op",
    hero_h1='Samen fietsen, <span>zonder gedoe</span>',
    hero_lead="Vind een rit in je buurt, plan je eigen rit en spreek af met wie meerijdt. OCG brengt fietsers, clubs en groepen samen, op iPhone, iPad en Android.",
    hero_cta1="Hoe het werkt", hero_cta2="Voor organisatoren", follow_us="Volg ons",
    how_eyebrow="Hoe het werkt", how_h2="Van rit vinden tot samen vertrekken",
    steps=[("Vind een rit", "Op het startscherm zie je ritten in je buurt en van je clubs. In de kalender staan ook de toertochten uit de bondskalender."),
           ("Rij mee", "Open een rit: organisator, afstand, tempo, vertrekpunt en het weer. Tik op <em>Ik kom</em> en je staat op de lijst."),
           ("Spreek af", "In de ritchat maak je praktische afspraken met iedereen die meerijdt. Na de rit geef je hem een score.")],
    tog_eyebrow="Samen", tog_h2="Fietsen is beter in groep",
    tog_lead="OCG draait om de mensen met wie je rijdt: je club, je team en de groep die zondag vertrekt.",
    feats=[("users", "Clubs", "Sluit aan bij een club en praat in de groepschat. In een ambassadeursclub rij je ook mee in een team."),
           ("chat", "Ritchat", "Praktische afspraken met iedereen die zich voor de rit aanmeldde."),
           ("cal", "Eén kalender", "Ritten van rijders en clubs en toertochten, per maand of als lijst, te filteren op afstand, soort rit en organisatie."),
           ("cloud", "Weer langs de route", "Temperatuur, wind en neerslag bij vertrek; met Rider+ ook onderweg.")],
    photo_ph="📷 Hier komt een foto van een groepsrit",
    org_pill="Nieuw", org_eyebrow="Voor organisatoren", org_h2="Organiseer je groepsritten voor anderen?",
    org_p="Voor professionals die fietsnetwerken uitbouwen en groepsritten organiseren: voor bedrijven, teams, events of een vaste groep klanten.",
    org_list=[("lock", "Besloten", "Een ambassadeursclub is standaard verborgen: wie de code niet heeft, ziet ze niet."),
              ("key", "Groepscode of persoonlijke codes", "Deel één groepscode met iedereen, of maak persoonlijke codes; deelnemers installeren de app en voeren de code in."),
              ("route", "Meer voor je deelnemers", "Ze rijden gratis mee en krijgen in jouw ritten je route (GPX) en het weer langs de route."),
              ("shield", "Beheerders en teams", "Je duidt beheerders aan die de clubritten plannen, elk met een begeleider. Werk met teams, elk met een teamlead en een eigen teamchat.")],
    org_card_h="Start als ambassadeur", org_card_p="Kies in de shop een startpakket: een club met 50 seats. Je krijgt de pakketcode per mail en geeft die in de app in.",
    org_btn="Naar de shop", org_subject="Ambassadeur OCG",
    plans_h2="Niveaus", plans_lead="Lanceringsactie: registreer je vóór 1 maart 2027 en Rider+ is gratis tot eind maart 2027. Daarna krijgen nieuwe accounts een welkomstperiode van 14 dagen Rider+.",
    plans_plus="Alles van {}, plus:", plans_amb_btn="Naar de shop",
    plans=[("Free Rider", ["Onbeperkt meerijden", "Lid van clubs, met groeps- en ritchat", "Route op de kaart, hoogtemeters en weer bij vertrek"]),
           ("Rider", ["Zelf ritten plannen: 5 per week, tot 20 deelnemers", "Route downloaden (GPX)"]),
           ("Rider+", ["Onbeperkt eigen ritten en deelnemers", "GPX-route aan je rit toevoegen", "Weer langs de route met grafieken", "Je eigen club (personal club) tot 30 leden, open of op uitnodiging met een persoonlijke code"]),
           ("Ambassadeur", ["Startpakket: een club met 50 seats, €96,80 incl. btw voor een jaar", "Extra seats, clubs en teams koop je los in de shop", "Een groepscode of persoonlijke codes; je leden zien in je clubritten alles zoals met Rider+"])],
    plans_note='Prijzen zie je in de app. Betalen en abonnementen verlopen via de App Store of Google Play. <a href="{support}#abonnementen">Vergelijk alle functies</a>',
    gt_eyebrow="OCG Goodies", gt_h2="Sjoepapkes: ventieldopjes met karakter",
    gt_p="Ventieldopjes uit de 3D-printer: koerstruitjes in Belgische kleuren, smileys en meer. Nu te koop in de OCG Shop; OCG-merchandise volgt later.",
    gt_btn="Naar de shop",
    ss_eyebrow="Nieuw: OCG Shop", ss_h="Sjoepapkes — ventieldopjes met karakter",
    ss_p="Koerstruitjes, smileys en emoji voor je ventiel. 1 voor €7,50 · 4 voor €20 · 8 voor €32 · verzending in België inbegrepen.",
    ss_btn="Naar de shop",
    f_tag="Samen fietsen, zonder gedoe.", f_app="De app", f_more="Meer", f_privacy="Privacy",
    f_legal="OCG is een app van Triple Solutions BV · ondernemingsnummer 0788.708.285",
    # shop (bestandsnaam blijft goodies.html: externe domeinen verwijzen naar /goodies)
    g_title="OCG Shop — Sjoepapkes en OCG-merchandise", g_desc="Sjoepapkes: ventieldopjes uit de 3D-printer voor Presta- en Schrader-ventielen. Verzending in België inbegrepen, in de rest van de EU gratis vanaf €40.",
    g_pill="Shop", g_h1="OCG Shop",
    g_lead="Kleine dingen voor wie graag fietst: Sjoepapkes-ventieldopjes, en binnenkort OCG-merchandise.",
    perks=["Verzending in België inbegrepen", "3D-geprint in België", "Ook naar de rest van de EU", "Betalen met Bancontact"],
    chips=["Alles", "Sjoepapkes", "Merchandise"], chips_label="Toon",
    sj_lead="Ventieldopjes uit de 3D-printer, voor Presta- en Schrader-ventielen. Geef je fiets een eigen gezicht.",
    deal="Hoe meer, hoe voordeliger — mix gerust", tier_tpl="{n} voor {p}",
    per_unit="/ stuk", on_request="Prijs op aanvraag", custom_pill="Op maat", card_go="Bekijk {}", custom_go="Vraag een prijs voor {}",
    merch_eyebrow="Merchandise", merch_h2="OCG-merchandise", merch_lead="Een kleine lijn met het OCG-logo. We laten het weten zodra ze er is.",
    merch_card_h="Binnenkort", merch_card_p="Wil je als eerste weten wanneer ze er is?", shop_btn="Hou me op de hoogte", shop_subject="OCG-merchandise",
    b2b_h="Bestellen voor een club of bedrijf?", b2b_p="Vink in het mandje \"Bestellen als bedrijf of club\" aan en vul je btw-nummer in; de naam vul je in bij het afrekenen. Je krijgt een factuur op naam van je organisatie.", b2b_btn="Meer over clubs",
    # ambassadeurspakketten (22/12)
    # binnenkort-stand (22/12)
    soon_tag='Binnenkort',
    soon_h='De OCG Shop opent binnenkort',
    soon_p='Je kan alles al bekijken; bestellen kan zodra de shop open is. Vragen? Mail naar info@opencyclinggroup.com.',
    soon_sj='Sjoepapkes zijn binnenkort te koop.', valve_off='Nog niet beschikbaar', notify_txt='{v} is er nog niet.', notify_model='{m} is er nog niet.', cart_gone='{p} is niet beschikbaar en is uit je mandje gehaald.', stock_max='{p}: nog {n} op voorraad.', notify_go='Laat me weten wanneer het er is', notify_subj='Laat me weten: {p} voor {v}', notify_body='Laat me weten wanneer {p} voor {v}-ventielen er zijn.',
    soon_pk='Ambassadeurspakketten zijn te koop zodra de nieuwe versie van de OCG-app er is.',
    soon_btn='Binnenkort te koop',
    gt_p_soon='Ventieldopjes uit de 3D-printer: koerstruitjes in Belgische kleuren, smileys en meer. Binnenkort te koop in de OCG Shop; OCG-merchandise volgt later.',
    org_card_h_soon='Start als ambassadeur',
    org_card_p_soon='Ambassadeurspakketten koop je binnenkort in de OCG Shop. Wil je nu al starten? Neem contact met ons op.',
    org_btn_soon='Neem contact op',
    org_link_soon='Bekijk de pakketten',
    pk_chip="Ambassadeur", pk_eyebrow="Voor clubs en organisatoren", pk_h2="Ambassadeur", pk_lead="Start of verleng je ambassadeursclub in OCG. Je krijgt een pakketcode per mail; je eerste geef je in de app in, daarna kan dat ook in het beheer.", pk_beheer='Al ambassadeur? Seats, pakketcodes en leden beheer je ook op je computer: <a href="{account}">Mijn account › Beheer voor ambassadeurs</a>.', pk_mail="Je pakketcode komt binnen enkele minuten in een aparte mail van OCG. Geen mail na 5 minuten? Kijk bij je ongewenste post. Geef ze in binnen 14 dagen; vanaf het ingeven loopt je pakket een jaar.", pk_incl="incl. btw", pk_from="vanaf", pk_crumb="Ambassadeur", pk_cart="Pakketcodes komen per mail, binnen enkele minuten na de betaling. Niets gekregen? Kijk bij je ongewenste post.",
    pk_req_amb="Je hebt Rider+ nodig om je startpakket in te geven. Rider+ moet lopen zolang je clubs actief zijn.", pk_req_other="Werkt pas na je startpakket Ambassadeur, en daarvoor heb je Rider+ nodig.",
    pk_terms_h="Zo werken pakketten", pk_terms=[("Startpakket", "je eerste stap: 1 club met 50 seats. Daarna koop je clubs, teams en seats bij."), ("Seat", "één lid in één ambassadeursclub, voor één clubjaar. Wie toetreedt, gebruikt een seat; die komt niet terug als het lid vertrekt."), ("Shared", "je seats die nog aan geen club hangen. Die geef je later aan de club die ze nodig heeft.")],
    # productpagina
    crumbs="Kruimelpad", qty_lbl="Aantal", valve_lbl="Ventiel", add_btn="In winkelmandje", unit1="dopje", unitN="dopjes", per_piece="per stuk",
    less="Minder", more="Meer", photos="Foto's", photo_n="Foto {}",
    facts=["Verzending in België inbegrepen, in de rest van de EU gratis vanaf €40", "Op bestelling geprint, in België in 2–4 dagen bij je", "Mix gerust: de korting geldt op je hele mandje"],
    # winkelmandje (lade)
    cart="Winkelmandje", close="Sluiten", empty="Je winkelmandje is leeg.", to_shop="Naar de shop", discount="Staffelkorting", ship="Verzending (België)", ship_eu="Buiten België: €10, gratis vanaf €40. Het juiste bedrag zie je bij het afrekenen.", free="Inbegrepen",
    total="Totaal (incl. btw)", qty_total="{n} {unit}: {p} · {u} per stuk", qty_cart="Met de {c} in je mandje: {n} dopjes voor {p}.", biz_h="Bestellen als bedrijf of club", biz_p="Vul hieronder je btw- of ondernemingsnummer in. De naam van je bedrijf of club vul je in bij het afrekenen.", vat_lbl="Btw- of ondernemingsnummer", vat_err="Dit btw-nummer klopt niet. Gebruik de vorm BE0123456789.", account="Mijn account", ac_title='Mijn account — OCG', ac_desc='Je bestellingen in de OCG Shop, of het beheer van je ambassadeursclubs.', ac_h1='Mijn account', ac_lead='Je bestellingen in de shop, of het beheer van je ambassadeursclubs.', ac_shop_pill='OCG Shop', ac_shop_h='Mijn bestellingen', ac_shop_p='Je bestellingen en je adressen. Je logt in met je e-mailadres en een code die je per mail krijgt.', ac_btn='Naar mijn shopaccount', ac_mail='Gebruik het e-mailadres van je bestelling.', ac_beh_pill='Voor ambassadeurs', ac_beh_h='Beheer voor ambassadeurs', ac_beh_p='Voor eigenaars en beheerders van een ambassadeursclub: seats, pakketcodes, leden, uitnodigingscodes en teams, op je computer.', ac_beh_btn='Naar het beheer', ac_beh_login='Log in met je OCG-account, hetzelfde als in de app.', ac_app='Ambassadeur word je in de OCG-app: geef je eerste pakketcode in bij <strong>Clubs › Toetreden met code</strong>. Daarna kan je ook in het beheer verder. Pakketcodes krijg je per mail.', ac_shopify='Je shopaccount en je OCG-account staan los van elkaar. Inloggen in de shop gebeurt op de beveiligde pagina van Shopify, het platform achter de OCG Shop.',
    checkout="Afrekenen", pay="Veilig betalen met Bancontact of kaart", checkout_soon="Afrekenen kan binnenkort.", checkout_busy="Even geduld, je gaat naar de beveiligde betaalpagina…", checkout_err="Afrekenen lukte niet. Probeer het opnieuw, of mail naar info@opencyclinggroup.com.", remove="Verwijderen",
    hint="Nog {k} {unit} en je betaalt {p} per dopje", hint_ship="", hint_best="{p} per dopje, de laagste prijs.", big_order='Meer dan {n} dopjes nodig? Contacteer ons via info@opencyclinggroup.com voor een grote bestelling.',
    # support
    s_title="OCG — Support en handleiding", s_desc="Veelgestelde vragen, handleiding, niveaus en contact voor de app OCG.",
    s_h1="Support", s_lead="Veelgestelde vragen, handleiding, niveaus en contact.", s_faq="Veelgestelde vragen", s_contact="Contact",
    cl_title="OCG — Clubs", cl_desc="Zo maak je een club aan in OCG, nodig je leden uit en werk je met beheerders en teams.",
    cl_nav="Clubs", cl_h1="Clubs", cl_lead="Zo maak je een club aan, nodig je leden uit en werk je met beheerders en teams.",
    cl_intro="In OCG bestaan twee soorten clubs: een personal club voor je eigen groep, en een ambassadeursclub voor clubs en organisaties, met teams. Lid zijn kan met elk niveau. Een personal club aanmaken vraagt Rider+.",
    cl_more='Een club aanmaken of beheren? Lees <a href="{clubs}">de uitleg over clubs</a>.',
    rel_nav="Wat is er nieuw", rel_title="OCG — Wat is er nieuw", rel_desc="Wat er nieuw is in elke versie van de OCG-app.",
    rel_h1="Wat is er nieuw", rel_lead="Per versie wat er voor jou veranderd is in de app.",
    # Nieuwste versie bovenaan. Na elke vrijgave aanvullen in NL, EN en FR (zie release-checklist).
    rel=[("1.5.0", "december 2026", "iOS en Android", [
            "<strong>Soort rit:</strong> kies Wieler, Gravel, MTB of Andere. Filter de Kalender op soort, afstand en organisatie, en kies hoe ver rond je adres je zoekt.",
            "<strong>Een rit aanmaken gaat sneller:</strong> afstand, snelheid en deelnemers staan als kaarten naast elkaar, bijstellen doe je met de pijltjes.",
            "<strong>Gebruik mijn locatie:</strong> vul het vertrekpunt, je adres of de vertrekplaats van je club in met je huidige plek en verschuif de pin waar nodig. OCG volgt je locatie niet.",
            "<strong>Je adres</strong> in je profiel zoek en kies je uit een lijst, zodat het altijd op de juiste plek op de kaart staat.",
            "<strong>Je startlocatie</strong> toon of verberg je op de kaart van een rit, ook bij bondsritten.",
            "<strong>Loopt je welkomstperiode of geschenk af,</strong> dan zie je op Home tot wanneer en hoe je verder kan.",
            "<strong>Juistere statistieken:</strong> geannuleerde ritten tellen niet meer mee.",
            "<strong>Niveaus:</strong> met Free Rider rijd je mee in alle ritten; zelf ritten plannen en routes downloaden kan vanaf Rider.",
            "<strong>Je eigen club met Rider+:</strong> altijd vindbaar, open of op uitnodiging met een persoonlijke code die je zelf deelt.",
            "<strong>Clubs:</strong> de eigenaar duidt beheerders aan en zij plannen de clubritten, elk met een begeleider. Teams zijn er voor ambassadeursclubs.",
            "<strong>Route uit RouteYou:</strong> deel een route in de RouteYou-app naar OCG, tik op Downloaden › GPX en de rit wordt voor je ingevuld.",
            "<strong>OCG werkt nu ook op de iPad.</strong>"]),
         ("1.4.0", "december 2026", "iOS en Android", [
            "<strong>Route uit Strava:</strong> deel een route in Strava naar OCG, of plak de link bij een nieuwe rit. Meld je één keer aan bij Strava, tik op \"GPX exporteren\" en de rit wordt voor je ingevuld. Een GPX-bestand van Garmin of Komoot kiezen kan nog altijd.",
            "<strong>Hoogtemeters</strong> op de ritkaart en in het ritdetail; met Rider+ ook het hoogteprofiel van de route.",
            "<strong>Op de ritkaart</strong> zie je hoe ver en in welke richting het vertrek ligt vanaf je adres.",
            "<strong>Licht of donker thema,</strong> naar keuze.",
            "<strong>Home is overzichtelijker:</strong> per onderdeel eerst één rit, tik op de titel om alles te zien.",
            "<strong>Beoordelen</strong> doe je met een tik op de sterren; de starttijd kies je per 5 minuten.",
            "<strong>Profiel en instellingen</strong> zijn herwerkt. Op Android kies je nu ook de taal van de app."]),
         ("1.2.0", "11 december 2026", "iOS en Android", [
            "<strong>Nu ook op Android:</strong> OCG staat in Google Play, met dezelfde functies als op iPhone.",
            "<strong>Routes toevoegen:</strong> exporteer je route als GPX-bestand uit Strava (via de website), Garmin of Komoot en open het met OCG, of kies het bij een nieuwe rit. Titel, afstand en vertrekplaats komen uit de route, en het tempo als de route tijden bevat. Een route toevoegen kan met Rider+.",
            "<strong>Eén abonnement:</strong> je abonnement hoort bij je account. Betaalde je in Google Play, dan geldt het ook op je iPhone; je beheert het in Google Play."]),
         ("1.1.0", "december 2026", "iOS", [
            "<strong>Kalender:</strong> één doorlopende lijst om door te scrollen. Je filtert op afstand, en ritten op dezelfde dag staan van dichtbij naar verder weg.",
            "<strong>Ambassadeursniveau:</strong> voor organisatoren. Besloten clubs en ritten, toegankelijk met één code; je deelnemers rijden mee met de Rider+-functies.",
            "<strong>Meldingen:</strong> na het aanmelden zie je eerst wat elke melding doet, en kies je zelf wat je wil ontvangen.",
            "<strong>Ritten aanmaken</strong> doe je voortaan met de + in de tabbalk; daar kies je ook de club en het team.",
            "<strong>Free Rider</strong> kan nu ook de route van een rit downloaden (GPX)."]),
         ("1.0", "30 november 2026", "iOS", [
            "Eerste versie in de App Store, in Europa.",
            "Ritten en de kalender, clubs en teams met groepschat, de ritchat en het weer bij vertrek."])],
    cl=[("Een club aanmaken", ["Ga naar <em>Clubs</em> en tik op <em>Club aanmaken</em>. Geef een naam en een korte beschrijving.",
                                "Een personal club is altijd zichtbaar in zoeken.",
                                "<strong>Toegang:</strong> op uitnodiging (standaard) of open, dan sluit iedereen aan met één tik.",
                                "<strong>Vertrekplaats:</strong> typ een adres of tik op <em>Gebruik mijn locatie</em>, en verschuif de pin waar nodig.",
                                "Je kan één personal club hebben. Een ambassadeursclub maak je als ambassadeur: zie <a href=\"index.html#organisatoren\">Voor organisatoren</a>."]),
        ("Leden uitnodigen", ["Tik op het ticket op de clubpagina en kies <em>Maak een persoonlijke code</em>. Elke code werkt één keer en is 7 dagen geldig. Deel of kopieer de code.",
                              "Het nieuwe lid gaat naar <em>Clubs</em>, tikt op <em>Toetreden met code</em> en vult de code in.",
                              "Is je club op uitnodiging, dan kunnen fietsers ook toegang vragen. Je keurt ze goed of weigert ze onder <em>Toegangsaanvragen</em>.",
                              "Bij een open club sluit iedereen aan met één tik.",
                              "Je eigen club heeft tot 30 leden, jij inbegrepen. Met meer leden start je een ambassadeursclub: het startpakket is een club met 50 seats, €96,80 incl. btw voor een jaar.",
                              "In een ambassadeursclub is er daarnaast één groepscode voor iedereen."]),
        ("Beheerders en clubritten", ["De eigenaar maakt leden beheerder. In een personal club kan een Free Rider geen beheerder zijn.",
                                      "Beheerders maken codes, behandelen aanvragen en kunnen leden verwijderen; in een ambassadeursclub beheren ze ook de teams.",
                                      "De eigenaar en de beheerders plannen de clubritten: kies bij het aanmaken de club. Een gewoon lid plant geen clubrit.",
                                      "Bij elke clubrit kies je een begeleider: standaard jijzelf, of de eigenaar, een beheerder of (in een ambassadeursclub) een teamlead.",
                                      "Clubritten tellen niet mee voor je eigen ritten per week. In een actieve personal club is er geen grens op het aantal deelnemers."]),
        ("Teams in een ambassadeursclub", ["Teams bestaan alleen in een ambassadeursclub. Een beheerder maakt teams aan, standaard tot 5, met een naam en een gemiddelde snelheid.",
                                           "Leden stappen zelf in en uit op de clubpagina.",
                                           "De eigenaar duidt per team één of meer teamleads aan; iemand leidt hoogstens één team.",
                                           "Een teamlead plant de ritten van zijn eigen team. Enkel teamleden kunnen zich ervoor inschrijven.",
                                           "Elk team heeft een eigen teamchat, naast de groepschat van de club."]),
        ("Seats in een ambassadeursclub", ["<strong>Een seat</strong> is het recht van één lid om één clubjaar in één ambassadeursclub te zitten. Een startpakket geeft 1 club met 50 seats; extra seats koop je in de shop.",
                                           "<strong>Een seat telt pas als iemand echt lid wordt:</strong> met een code, via een open club of een aanvaarde aanvraag. Een code maken of delen kost niets. De eigenaar neemt geen seat; beheerders en teamleads wel.",
                                           "Een gebruikte seat komt niet terug als het lid vertrekt. Wie in hetzelfde clubjaar opnieuw toetreedt, houdt zijn seat. Lid van twee clubs is twee seats.",
                                           "<strong>Seats van de club</strong> hangen vast aan één club. Ze vervallen samen met de club op de clubdatum, gaan niet mee naar het volgende clubjaar en kunnen niet terug naar Shared.",
                                           "<strong>Shared</strong> zijn je seats die nog aan geen club hangen. Ze blijven een jaar geldig vanaf het ingeven van de pakketcode, zolang ze niet gebruikt zijn. Uit Shared gaat altijd eerst wat het eerst vervalt.",
                                           "<strong>Als de seats van de club op zijn,</strong> kies je wat er gebeurt: <em>automatisch uit Shared</em>, <em>manueel</em> (een beheerder bevestigt elke aanmelding) of <em>niet</em> (de club is vol).",
                                           "<strong>Verlengen</strong> kan vanaf 30 dagen vóór de clubdatum, in de app via <em>Club instellingen › Verlengen</em>. Je kiest wie mee verlengt; elk verlengd lid neemt een seat voor het nieuwe clubjaar. Je hebt een club in je voorraad nodig en genoeg seats: een club tot 50 leden verlengt zo telkens met één startpakket.",
                                           "<strong>Ons advies:</strong> laat bijgekochte seats in Shared en zet de club op <em>automatisch uit Shared</em>. Zo neemt elke club wat ze nodig heeft, en verlies je geen seats op een clubdatum."], "seats"),
        ("Eigenaar en rustmodus", ["De eigenaar kan de club overdragen aan een lid met Rider+ dat nog geen personal club heeft. Pas daarna kan de eigenaar de club verlaten.",
                                   "Enkel de eigenaar kan de club verwijderen. De ritten en de chat verdwijnen dan voor alle leden. Dat kan niet ongedaan gemaakt worden.",
                                   "Een personal club blijft actief zolang de eigenaar Rider+ heeft, en nog 14 dagen daarna. Daarna gaat ze in rustmodus: de club blijft werken, maar niemand nieuw komt erbij. Een lid met Rider+ kan ze dan overnemen en weer actief maken."])],
    s_guide="Handleiding",
    guide=[("Account en profiel.", "Maak een account met je e-mailadres en een wachtwoord van minstens 8 tekens, met letters en cijfers. Vul je alias in en zoek je adres: kies het uit de lijst, of tik op <em>Gebruik mijn locatie</em>. Kies twee stralen: de <em>lokale straal</em> voor ritten in de buurt op het startscherm, de <em>uitgebreide straal</em> om in de kalender te zien welke starts dichtbij liggen (groen). In de Kalender filter je op beide."),
           ("Een rit vinden.", "Op <em>Home</em> staan je volgende ritten, de ritten van je clubs en ritten in de buurt. In de <em>Kalender</em> zie je alles per maand, met filters op afstand (lokaal, uitgebreid of geen straal), soort rit (Wieler, Gravel, MTB, Andere) en organisatie (individueel, club of bond)."),
           ("Meerijden.", "Open een rit: je ziet de organisator, afstand, tempo en duur, het vertrekpunt en het weer. Tik op <em>Ik kom</em>. Afmelden kan tot het vertrek."),
           ("Zelf een rit plannen.", "Vanaf Rider: tik op de gele <strong>+</strong> onderaan. Kies het soort rit en vul titel, vertrek (of <em>Gebruik mijn locatie</em>), afstand en tempo in. Met Rider+ voeg je een route toe: een GPX-bestand, of gedeeld vanuit Strava of RouteYou. Dan worden afstand en duur berekend."),
           ("Afspreken.", "Na je aanmelding open je de <em>ritchat</em> via de gele knop naast de organisator. Hij sluit 4 uur na de geschatte aankomst."),
           ("Na de rit.", "Je kan de rit tot 24 uur na de aankomst een score geven. Je notitie is enkel zichtbaar voor de organisator en, bij een clubrit, de begeleider; de anderen zien het gemiddelde."),
           ("Clubs.", "Onder <em>Clubs</em> zoek je een club en vraag je toegang, of treed je toe met een code. Met Rider+ maak je je eigen club aan en nodig je leden uit.")],
    faq=[("Waarom kan ik als Free Rider geen rit plannen?", "Met Free Rider rijd je mee in alle ritten. Zelf ritten plannen en routes downloaden kan vanaf Rider. In een ambassadeursclub plannen de beheerders en teamleads ook zonder eigen abonnement."),
         ("Wie plant de ritten in mijn club?", "De eigenaar en de beheerders, voor de hele club. In een ambassadeursclub plant een teamlead ook de ritten van zijn eigen team. Bij elke clubrit kies je een begeleider. Een gewoon lid plant geen clubrit."),
         ("Waar zijn de teams van mijn club?", "Teams bestaan alleen in een ambassadeursclub. In een personal club zijn de teams verdwenen; hun ritten werden ritten voor de hele club."),
         ("Wanneer gebruik ik een seat?", "Pas als iemand echt lid wordt van je ambassadeursclub. Een code maken of delen kost niets, en de eigenaar neemt geen seat. Een gebruikte seat komt niet terug als het lid vertrekt. Meer in <a href=\"{clubs}\">Seats in een ambassadeursclub</a>."),
         ("Wat is het verschil tussen Shared en de seats van de club?", "Seats van de club hangen vast aan één club en vervallen op de clubdatum. Seats in Shared hangen nog aan geen club en blijven een jaar geldig vanaf het ingeven. Laat bijgekochte seats in Shared en zet de club op <em>automatisch uit Shared</em>: dan neemt ze er zelf uit wanneer ze een seat nodig heeft."),
         ("Hoe verleng ik mijn ambassadeursclub?", "Vanaf 30 dagen vóór de clubdatum, in de app via <em>Club instellingen › Verlengen</em>. Je kiest wie mee verlengt. Een club tot 50 leden verleng je met één nieuw startpakket. Seats van het vorige clubjaar gaan niet mee."),
         ("Volgt OCG mijn locatie?", "Nee. Je locatie wordt enkel gevraagd als je op <em>Gebruik mijn locatie</em> tikt, één keer, om een vertrekpunt, je adres of de vertrekplaats van je club in te vullen. Ritten in de buurt en je startlocatie op de kaart komen uit het adres in je profiel."),
         ("Hoe zet ik een route uit RouteYou of Strava in een rit?", "Deel de route vanuit de RouteYou- of Strava-app naar OCG. Bij RouteYou tik je op <em>Downloaden › GPX</em>; bij Strava meld je je één keer aan en tik je op <em>GPX exporteren</em>. De rit wordt voor je ingevuld. RouteYou geeft geen snelheid mee: die vul je zelf in. Een route toevoegen kan met Rider+, of als beheerder van een ambassadeursclub voor een rit in die club."),
         ("Werkt OCG op de iPad?", "Ja, sinds versie 1.5, met dezelfde account als op je iPhone."),
         ("Wat gebeurt er na de lanceringsactie?", "Wie zich vóór 1 maart 2027 registreert, heeft Rider+ gratis tot eind maart 2027. Niets verlengt vanzelf: kies je geen abonnement, dan ga je verder als Free Rider en betaal je niets. Op Home zie je tot wanneer je Rider+ loopt en hoe je verder kan; een abonnement kies je in <em>Profiel › Abonnement</em>. Een personal club blijft nog 14 dagen actief na het einde van je Rider+. Nieuwe accounts krijgen vanaf 1 maart 2027 een welkomstperiode van 14 dagen Rider+.")],
    pw="Wachtwoord vergeten? Tik op het inlogscherm op <em>Wachtwoord vergeten?</em>: je krijgt een code van 8 cijfers per mail.",
    s_plans="Niveaus",
    cmp_head=["Functie", "Free Rider", "Rider", "Rider+"],
    cmp=[("Deelnemen aan ritten", "onbeperkt", "onbeperkt", "onbeperkt"), ("Clubs en groepschat", "✓", "✓", "✓"),
         ("Eigen ritten per week", "–", "5", "onbeperkt"), ("Deelnemers per rit", "–", "tot 20", "onbeperkt"),
         ("Route bekijken op de kaart", "✓", "✓", "✓"), ("Hoogtemeters", "✓", "✓", "✓"), ("Hoogteprofiel", "–", "–", "✓"), ("Route downloaden (GPX)", "–", "✓", "✓"),
         ("Route toevoegen aan je rit (GPX, Strava, RouteYou)", "–", "–", "✓"), ("Weer bij vertrek", "✓", "✓", "✓"),
         ("Weer langs de route met grafieken", "–", "–", "✓"), ("Ritchat", "✓", "✓", "✓"),
         ("Eigen club aanmaken en beheren", "–", "–", "tot 30 leden")],
    apple="Betalen en abonnementen verlopen via de App Store of Google Play. Stoppen of wijzigen kan op je iPhone of iPad via Instellingen › je naam › Abonnementen, op Android in Google Play › je profielfoto › Betalingen en abonnementen › Abonnementen.",
    c_h="Een vraag, een probleem of een idee?", c_p="Mail ons, we antwoorden zo snel mogelijk.",
    del_h="Je account verwijderen",
    del_acc='In de app: <strong>Profiel › Account verwijderen</strong>. Zonder de app: mail naar <a href="mailto:{mail}">{mail}</a> vanaf het e-mailadres van je account en vraag om je account te verwijderen. We doen dat binnen een maand en bevestigen het per mail.',
    del_list=["<strong>Gewist:</strong> je login, je profiel (naam, alias, e-mail, adres, coördinaten), je profielfoto, je toestellen en meldingsvoorkeuren, je club- en teamlidmaatschappen, je abonnementsgegevens bij ons en je inschrijvingen op komende ritten.",
              "<strong>Afgelast:</strong> komende ritten die je plande; de deelnemers krijgen een melding.",
              "<strong>Blijft, zonder je naam</strong> (als \"Verwijderd lid\"): voorbije ritten, deelnames en chatberichten, zodat de geschiedenis van de anderen klopt.",
              "Je abonnement stop je zelf bij Apple of in Google Play; je account verwijderen stopt de betaling niet."], read_priv='Lees ook het <a href="{privacy}">privacybeleid</a>.',
),
"en": dict(
    html_lang="en", title="OCG — Open Cycling Group · ride together, without the hassle",
    desc="OCG is an app for riding together: find and plan rides, clubs and teams, a calendar with organised rides and the weather along your route.",
    nav_how="How it works", nav_together="Together", nav_org="Organisers", nav_plans="Tiers", nav_goodies="Shop", nav_support="Support",
    soon="Now on the App Store and Google Play", store_pre="Coming soon to the", store_live="Download on the", store_live_android="Get it on", store_pre_android="Coming soon on",
    hero_h1='Ride together, <span>without the hassle</span>',
    hero_lead="Find a ride nearby, plan your own and agree on the details with everyone who joins. OCG brings riders, clubs and groups together, on iPhone, iPad and Android.",
    hero_cta1="How it works", hero_cta2="For organisers", follow_us="Follow us",
    how_eyebrow="How it works", how_h2="From finding a ride to rolling out together",
    steps=[("Find a ride", "The home screen shows rides nearby and from your clubs. The calendar also lists organised rides from the federation calendar."),
           ("Join", "Open a ride: organiser, distance, pace, start and the weather. Tap <em>I'm in</em> and you're on the list."),
           ("Make arrangements", "Use the ride chat to sort out the details with everyone who's joining. After the ride, give it a score.")],
    tog_eyebrow="Together", tog_h2="Cycling is better in a group",
    tog_lead="OCG is about the people you ride with: your club, your team and the group heading out on Sunday.",
    feats=[("users", "Clubs", "Join a club and talk in the group chat. In an ambassador club you can also ride in a team."),
           ("chat", "Ride chat", "Practical arrangements with everyone who signed up for the ride."),
           ("cal", "One calendar", "Rides from riders and clubs and organised rides, by month or as a list, filtered by distance, ride type and organisation."),
           ("cloud", "Weather along the route", "Temperature, wind and rain at the start; with Rider+ along the way too.")],
    photo_ph="📷 A group ride photo goes here",
    org_pill="New", org_eyebrow="For organisers", org_h2="Do you organise group rides for others?",
    org_p="For professionals who build cycling networks and organise group rides: for companies, teams, events or a regular group of clients.",
    org_list=[("lock", "Private", "An ambassador club is hidden by default: without the code, nobody sees it."),
              ("key", "Group code or personal codes", "Share one group code with everyone, or create personal codes; participants install the app and enter the code."),
              ("route", "More for your participants", "They ride along for free and get your route (GPX) and the weather along the route in your rides."),
              ("shield", "Admins and teams", "You appoint admins who plan the club rides, each with a guide. Work with teams, each with a team lead and its own team chat.")],
    org_card_h="Become an ambassador", org_card_p="Choose a starter pack in the shop: a club with 50 seats. You receive the package code by email and enter it in the app.",
    org_btn="To the shop", org_subject="OCG Ambassador",
    plans_h2="Tiers", plans_lead="Launch offer: sign up before 1 March 2027 and Rider+ is free until the end of March 2027. After that, new accounts get a 14-day welcome period of Rider+.",
    plans_plus="Everything in {}, plus:", plans_amb_btn="To the shop",
    plans=[("Free Rider", ["Join unlimited rides", "Club member, with group and ride chat", "Route on the map, elevation gain and weather at the start"]),
           ("Rider", ["Plan your own rides: 5 per week, up to 20 riders", "Download the route (GPX)"]),
           ("Rider+", ["Unlimited own rides and riders", "Add a GPX route to your ride", "Weather along the route with charts", "Your own club (personal club) for up to 30 members, open or by invitation with a personal code"]),
           ("Ambassador", ["Starter pack: a club with 50 seats, €96.80 incl. VAT for one year", "Buy extra seats, clubs and teams separately in the shop", "A group code or personal codes; your members see everything in your club rides as with Rider+"])],
    plans_note='Prices are shown in the app. Payments and subscriptions go through the App Store or Google Play. <a href="{support}#subscriptions">Compare all features</a>',
    gt_eyebrow="OCG Goodies", gt_h2="Sjoepapkes: valve caps with character",
    gt_p="3D-printed valve caps: jerseys in Belgian colours, smileys and more. Now available in the OCG Shop; OCG merchandise will follow later.",
    gt_btn="Visit the shop",
    ss_eyebrow="New: OCG Shop", ss_h="Sjoepapkes — valve caps with character",
    ss_p="Jerseys, smileys and emoji for your valve. 1 for €7.50 · 4 for €20 · 8 for €32 · shipping in Belgium included.",
    ss_btn="Visit the shop",
    f_tag="Ride together, without the hassle.", f_app="The app", f_more="More", f_privacy="Privacy",
    f_legal="OCG is an app by Triple Solutions BV · company number 0788.708.285",
    g_title="OCG Shop — Sjoepapkes and OCG merchandise", g_desc="Sjoepapkes: 3D-printed valve caps for Presta and Schrader valves. Shipping in Belgium included, free elsewhere in the EU from €40.",
    g_pill="Shop", g_h1="OCG Shop",
    g_lead="Little things for people who love to ride: Sjoepapkes valve caps, and OCG merchandise soon.",
    perks=["Shipping in Belgium included", "3D-printed in Belgium", "We also ship across the EU", "Pay with Bancontact"],
    chips=["All", "Sjoepapkes", "Merchandise"], chips_label="Show",
    sj_lead="3D-printed valve caps for Presta and Schrader valves. Give your bike a face of its own.",
    deal="The more you buy, the more you save — mix as you like", tier_tpl="{n} for {p}",
    per_unit="/ each", on_request="Price on request", custom_pill="Custom", card_go="View {}", custom_go="Ask for a price for {}",
    merch_eyebrow="Merchandise", merch_h2="OCG merchandise", merch_lead="A small line with the OCG logo. We'll let you know as soon as it's ready.",
    merch_card_h="Coming soon", merch_card_p="Want to be the first to know when it's ready?", shop_btn="Keep me posted", shop_subject="OCG merchandise",
    b2b_h="Ordering for a club or company?", b2b_p="In the basket, tick \"Order as a business or club\" and enter your VAT number; you add the name at checkout. You'll get an invoice in your organisation's name.", b2b_btn="More about clubs",
    # ambassadeurspakketten (22/12)
    # binnenkort-stand (22/12)
    soon_tag='Coming soon',
    soon_h='The OCG Shop opens soon',
    soon_p='You can already browse everything; ordering opens when the shop does. Questions? Email info@opencyclinggroup.com.',
    soon_sj='Sjoepapkes will be on sale soon.', valve_off='Not yet available', notify_txt='{v} is not available yet.', notify_model='{m} is not available yet.', cart_gone='{p} is not available and was removed from your basket.', stock_max='{p}: only {n} left.', notify_go='Notify me when it is ready', notify_subj='Let me know: {p} for {v}', notify_body='Please let me know when {p} for {v} valves are available.',
    soon_pk='Ambassador packages go on sale once the new version of the OCG app is out.',
    soon_btn='Coming soon',
    gt_p_soon='3D-printed valve caps: jerseys in Belgian colours, smileys and more. Coming soon to the OCG Shop; OCG merchandise will follow later.',
    org_card_h_soon='Become an ambassador',
    org_card_p_soon='Ambassador packages will soon be available in the OCG Shop. Want to start now? Get in touch.',
    org_btn_soon='Get in touch',
    org_link_soon='See the packages',
    pk_chip="Ambassador", pk_eyebrow="For clubs and organisers", pk_h2="Ambassador", pk_lead="Start or renew your ambassador club in OCG. You receive a package code by email; you enter the first one in the app, after that also in the management.", pk_beheer='Already an ambassador? You can also manage seats, package codes and members on your computer: <a href="{account}">My account › Management for ambassadors</a>.', pk_mail="Your package code arrives within a few minutes in a separate email from OCG. No email after 5 minutes? Check your junk folder. Enter it within 14 days; your package runs for one year from the day you enter it.", pk_incl="incl. VAT", pk_from="from", pk_crumb="Ambassador", pk_cart="Package codes arrive by email, within a few minutes of payment. Nothing received? Check your junk folder.",
    pk_req_amb="You need Rider+ to enter your starter package. Rider+ must keep running as long as your clubs are active.", pk_req_other="Works only after your Ambassador starter package, and for that you need Rider+.",
    pk_terms_h="How packages work", pk_terms=[("Starter package", "your first step: 1 club with 50 seats. After that you add clubs, teams and seats."), ("Seat", "one member in one ambassador club, for one club year. Whoever joins uses a seat; it does not come back when the member leaves."), ("Shared", "your seats that are not yet tied to a club. You give them later to the club that needs them.")],
    crumbs="Breadcrumb", qty_lbl="Quantity", valve_lbl="Valve", add_btn="Add to basket", unit1="cap", unitN="caps", per_piece="each",
    less="Fewer", more="More", photos="Photos", photo_n="Photo {}",
    facts=["Shipping in Belgium included, free elsewhere in the EU from €40", "Printed to order, in Belgium with you in 2–4 days", "Mix as you like: the discount applies to your whole basket"],
    cart="Basket", close="Close", empty="Your basket is empty.", to_shop="Go to the shop", discount="Volume discount", ship="Shipping (Belgium)", ship_eu="Outside Belgium: €10, free from €40. You see the exact amount at checkout.", free="Included",
    total="Total (incl. VAT)", qty_total="{n} {unit}: {p} · {u} per cap", qty_cart="With the {c} in your basket: {n} caps for {p}.", biz_h="Order as a business or club", biz_p="Enter your VAT or company number below. You add the name of your business or club at checkout.", vat_lbl="VAT or company number", vat_err="This VAT number does not look right. Use the format BE0123456789.", account="My account", ac_title='My account — OCG', ac_desc='Your orders in the OCG Shop, or the management of your ambassador clubs.', ac_h1='My account', ac_lead='Your orders in the shop, or the management of your ambassador clubs.', ac_shop_pill='OCG Shop', ac_shop_h='My orders', ac_shop_p='Your orders and your addresses. You sign in with your email address and a code we send you by email.', ac_btn='To my shop account', ac_mail='Use the email address of your order.', ac_beh_pill='For ambassadors', ac_beh_h='Management for ambassadors', ac_beh_p='For owners and admins of an ambassador club: seats, package codes, members, invite codes and teams, on your computer.', ac_beh_btn='To the management', ac_beh_login='Sign in with your OCG account, the same as in the app.', ac_app='You become an ambassador in the OCG app: enter your first package code under <strong>Clubs › Join with code</strong>. After that you can also continue in the management. Package codes come by email.', ac_shopify='Your shop account and your OCG account are separate. You sign in to the shop on the secure page of Shopify, the platform behind the OCG Shop.',
    checkout="Checkout", pay="Secure payment with Bancontact or card", checkout_soon="Checkout is coming soon.", checkout_busy="One moment, taking you to the secure payment page…", checkout_err="Checkout did not go through. Please try again, or email info@opencyclinggroup.com.", remove="Remove",
    hint="{k} more {unit} and you pay {p} per cap", hint_ship="", hint_best="{p} per cap, our lowest price.", big_order='Need more than {n} caps? Contact us at info@opencyclinggroup.com for a large order.',
    s_title="OCG — Support and guide", s_desc="Frequently asked questions, guide, tiers and contact for the OCG app.",
    s_h1="Support", s_lead="Frequently asked questions, guide, tiers and contact.", s_faq="Frequently asked questions", s_contact="Contact",
    cl_title="OCG — Clubs", cl_desc="How to create a club in OCG, invite members and work with admins and teams.",
    cl_nav="Clubs", cl_h1="Clubs", cl_lead="How to create a club, invite your members and work with admins and teams.",
    cl_intro="OCG has two kinds of club: a personal club for your own group, and an ambassador club for clubs and organisations, with teams. Anyone can be a member, on any tier. Creating a personal club requires Rider+.",
    cl_more='Creating or managing a club? Read <a href="{clubs}">the guide to clubs</a>.',
    rel_nav="What's new", rel_title="OCG — What's new", rel_desc="What's new in each version of the OCG app.",
    rel_h1="What's new", rel_lead="What changed for you in each version of the app.",
    rel=[("1.5.0", "December 2026", "iOS and Android", [
            "<strong>Ride type:</strong> choose Road, Gravel, MTB or Other. Filter the calendar by type, distance and organisation, and choose how far around your address to look.",
            "<strong>Creating a ride is quicker:</strong> distance, speed and participants sit side by side as cards, adjust them with the arrows.",
            "<strong>Use my location:</strong> fill in the start, your address or your club's meeting point with your current position and move the pin where needed. OCG does not track your location.",
            "<strong>Your address</strong> in your profile: search for it and pick it from a list, so it always lands in the right spot on the map.",
            "<strong>Your start location:</strong> show or hide it on a ride's map, also for federation rides.",
            "<strong>When your welcome period or gift is ending,</strong> Home shows until when and how to continue.",
            "<strong>More accurate statistics:</strong> cancelled rides no longer count.",
            "<strong>Tiers:</strong> with Free Rider you join every ride; planning your own rides and downloading routes starts at Rider.",
            "<strong>Your own club with Rider+:</strong> always findable, open or by invitation with a personal code you share yourself.",
            "<strong>Clubs:</strong> the owner appoints admins, who plan the club rides, each with a guide. Teams are for ambassador clubs.",
            "<strong>Routes from RouteYou:</strong> share a route in the RouteYou app to OCG, tap Download › GPX and the ride is filled in for you.",
            "<strong>OCG now also runs on iPad.</strong>"]),
         ("1.4.0", "December 2026", "iOS and Android", [
            "<strong>Routes from Strava:</strong> share a route in Strava to OCG, or paste the link when creating a ride. Sign in to Strava once, tap \"Export GPX\" and the ride is filled in for you. You can still pick a GPX file from Garmin or Komoot.",
            "<strong>Elevation gain</strong> on the ride card and in the ride details; with Rider+ also the route's elevation profile.",
            "<strong>The ride card</strong> shows how far and in which direction the start is from your address.",
            "<strong>Light or dark theme,</strong> your choice.",
            "<strong>Home is clearer:</strong> one ride per section first, tap the title to see them all.",
            "<strong>Rate a ride</strong> with a tap on the stars; start times are set in steps of 5 minutes.",
            "<strong>Profile and settings</strong> have been reworked. On Android you can now also choose the app language."]),
         ("1.2.0", "11 December 2026", "iOS and Android", [
            "<strong>Now on Android:</strong> OCG is on Google Play, with the same features as on iPhone.",
            "<strong>Add routes:</strong> export your route as a GPX file from Strava (on the website), Garmin or Komoot and open it with OCG, or pick it when you create a ride. Title, distance and start come from the route, and the pace too when the route has times. Adding a route needs Rider+.",
            "<strong>One subscription:</strong> your subscription belongs to your account. Paid in Google Play? It also counts on your iPhone; you manage it in Google Play."]),
         ("1.1.0", "December 2026", "iOS", [
            "<strong>Calendar:</strong> one continuous list to scroll through. Filter by distance; rides on the same day are sorted from nearest to furthest.",
            "<strong>Ambassador level:</strong> for organisers. Private clubs and rides, open with a single code; your participants ride along with the Rider+ features.",
            "<strong>Notifications:</strong> after signing up you first see what each notification does, and you choose what you want to receive.",
            "<strong>Creating rides</strong> now happens with the + in the tab bar, where you also pick the club and team.",
            "<strong>Free Rider</strong> can now download a ride's route too (GPX)."]),
         ("1.0", "30 November 2026", "iOS", [
            "First version in the App Store, in Europe.",
            "Rides and the calendar, clubs and teams with group chat, the ride chat and the weather at the start."])],
    cl=[("Create a club", ["Go to <em>Clubs</em> and tap <em>Create club</em>. Give it a name and a short description.",
                           "A personal club is always visible in search.",
                           "<strong>Access:</strong> by invitation (the default) or open, so anyone can join with a single tap.",
                           "<strong>Meeting point:</strong> type an address or tap <em>Use my location</em>, and move the pin where needed.",
                           "You can have one personal club. An ambassador club is created by an ambassador: see <a href=\"index-en.html#organisatoren\">For organisers</a>."]),
        ("Invite members", ["Tap the ticket on the club page and choose <em>Make a personal code</em>. Each code works once and is valid for 7 days. Share or copy the code.",
                            "The new member goes to <em>Clubs</em>, taps <em>Join with code</em> and enters the code.",
                            "If your club is by invitation, riders can also request access. You accept or decline them under <em>Access requests</em>.",
                            "An open club can be joined with a single tap.",
                            "Your own club has up to 30 members, you included. For more members, start an ambassador club: the starter pack is a club with 50 seats, €96.80 incl. VAT for one year.",
                            "An ambassador club also has one group code for everyone."]),
        ("Admins and club rides", ["The owner makes members admin. In a personal club, a Free Rider cannot be an admin.",
                                   "Admins create codes, handle requests and can remove members; in an ambassador club they also manage the teams.",
                                   "The owner and the admins plan the club rides: pick the club when you create the ride. A regular member does not plan club rides.",
                                   "For each club ride you choose a guide: yourself by default, or the owner, an admin or (in an ambassador club) a team lead.",
                                   "Club rides don't count towards your own rides per week. In an active personal club there is no limit on the number of riders."]),
        ("Teams in an ambassador club", ["Teams only exist in an ambassador club. An admin creates teams, up to 5 as standard, with a name and an average speed.",
                                         "Members join and leave teams themselves on the club page.",
                                         "The owner appoints one or more team leads per team; someone leads at most one team.",
                                         "A team lead plans the rides of their own team. Only team members can sign up for them.",
                                         "Every team has its own team chat, next to the club's group chat."]),
        ("Seats in an ambassador club", ["<strong>A seat</strong> is the right of one member to be in one ambassador club for one club year. A starter package gives 1 club with 50 seats; you buy extra seats in the shop.",
                                           "<strong>A seat only counts when someone really becomes a member:</strong> with a code, through an open club or an accepted request. Making or sharing a code costs nothing. The owner takes no seat; admins and team leads do.",
                                           "A used seat does not come back when the member leaves. Whoever rejoins in the same club year keeps their seat. A member of two clubs is two seats.",
                                           "<strong>Seats of the club</strong> are tied to one club. They expire together with the club on its club date, do not carry over to the next club year and cannot go back to Shared.",
                                           "<strong>Shared</strong> are your seats that are not yet tied to a club. They stay valid for one year from the day you enter the package code, as long as they are not used. Shared always gives first what expires first.",
                                           "<strong>When the club's seats run out,</strong> you choose what happens: <em>automatically from Shared</em>, <em>manual</em> (an admin confirms each request) or <em>not</em> (the club is full).",
                                           "<strong>Renewing</strong> is possible from 30 days before the club date, in the app via <em>Club settings › Renew</em>. You choose who renews; each renewed member takes a seat for the new club year. You need a club in your stock and enough seats: a club of up to 50 members renews with one starter package each time.",
                                           "<strong>Our advice:</strong> keep extra seats in Shared and set the club to <em>automatically from Shared</em>. That way each club takes what it needs, and you lose no seats on a club date."], "seats"),
        ("Owner and resting clubs", ["The owner can hand the club over to a member with Rider+ who doesn't have a personal club yet. Only then can the owner leave the club.",
                                 "Only the owner can delete the club. Its rides and chat then disappear for all members. This cannot be undone.",
                                 "A personal club stays active as long as its owner has Rider+, and for 14 days after that. Then the club is resting: it keeps working, but nobody new can join. A member with Rider+ can then take the club over and make it active again."])],
    s_guide="Guide",
    guide=[("Account and profile.", "Create an account with your email and a password of at least 8 characters with letters and digits. Add your alias and search for your address: pick it from the list, or tap <em>Use my location</em>. Choose two radii: the <em>local radius</em> for rides nearby on the home screen, the <em>extended radius</em> to see in the calendar which starts are close (green). In the Calendar you can filter on both."),
           ("Find a ride.", "<em>Home</em> lists your next rides, your clubs' rides and rides nearby. The <em>Calendar</em> shows everything by month, with filters for distance (local, extended or no radius), ride type (Road, Gravel, MTB, Other) and organisation (individual, club or federation)."),
           ("Join.", "Open a ride to see the organiser, distance, pace and duration, the start and the weather. Tap <em>I'm in</em>. You can leave until the start."),
           ("Plan a ride.", "From Rider: tap the yellow <strong>+</strong> at the bottom. Pick the ride type and enter a title, start (or <em>Use my location</em>), distance and pace. With Rider+ you add a route: a GPX file, or shared from Strava or RouteYou. Distance and duration are then calculated."),
           ("Make arrangements.", "Once signed up, open the <em>ride chat</em> with the yellow button next to the organiser. It closes 4 hours after the expected finish."),
           ("After the ride.", "You can score the ride until 24 hours after the finish. Your note is visible only to the organiser and, for a club ride, the guide; others see the average."),
           ("Clubs.", "Under <em>Clubs</em>, find a club and request access, or join with a code. With Rider+ you create your own club and invite members.")],
    faq=[("Why can't I plan a ride as a Free Rider?", "With Free Rider you join every ride. Planning your own rides and downloading routes starts at Rider. In an ambassador club, admins and team leads also plan rides without a subscription of their own."),
         ("Who plans the rides in my club?", "The owner and the admins, for the whole club. In an ambassador club a team lead also plans the rides of their own team. For each club ride you choose a guide. A regular member does not plan club rides."),
         ("Where are my club's teams?", "Teams only exist in an ambassador club. In a personal club the teams have gone; their rides became rides for the whole club."),
         ("When do I use a seat?", "Only when someone really becomes a member of your ambassador club. Making or sharing a code costs nothing, and the owner takes no seat. A used seat does not come back when the member leaves. More in <a href=\"{clubs}\">Seats in an ambassador club</a>."),
         ("What is the difference between Shared and the seats of the club?", "Seats of the club are tied to one club and expire on the club date. Seats in Shared are not yet tied to a club and stay valid for one year from the day you enter them. Keep extra seats in Shared and set the club to <em>automatically from Shared</em>: it then takes a seat itself when it needs one."),
         ("How do I renew my ambassador club?", "From 30 days before the club date, in the app via <em>Club settings › Renew</em>. You choose who renews. A club of up to 50 members renews with one new starter package. Seats from the previous club year do not carry over."),
         ("Does OCG track my location?", "No. Your location is only requested when you tap <em>Use my location</em>, once, to fill in a start, your address or your club's meeting point. Rides nearby and your start location on the map come from the address in your profile."),
         ("How do I put a route from RouteYou or Strava in a ride?", "Share the route from the RouteYou or Strava app to OCG. In RouteYou tap <em>Download › GPX</em>; in Strava sign in once and tap <em>Export GPX</em>. The ride is filled in for you. RouteYou does not pass on a speed: you enter it yourself. Adding a route needs Rider+, or being an admin of an ambassador club for a ride in that club."),
         ("Does OCG work on iPad?", "Yes, since version 1.5, with the same account as on your iPhone."),
         ("What happens after the launch offer?", "Anyone who signs up before 1 March 2027 has Rider+ for free until the end of March 2027. Nothing renews by itself: if you don't choose a subscription, you continue as a Free Rider and pay nothing. Home shows until when your Rider+ runs and how to continue; you choose a subscription under <em>Profile › Subscription</em>. A personal club stays active for 14 days after your Rider+ ends. From 1 March 2027, new accounts get a 14-day welcome period of Rider+.")],
    pw="Forgot your password? Tap <em>Forgot password?</em> on the sign-in screen to get an 8-digit code by email.",
    s_plans="Tiers",
    cmp_head=["Feature", "Free Rider", "Rider", "Rider+"],
    cmp=[("Join rides", "unlimited", "unlimited", "unlimited"), ("Clubs and group chat", "✓", "✓", "✓"),
         ("Own rides per week", "–", "5", "unlimited"), ("Riders per ride", "–", "up to 20", "unlimited"),
         ("View the route on the map", "✓", "✓", "✓"), ("Elevation gain", "✓", "✓", "✓"), ("Elevation profile", "–", "–", "✓"), ("Download routes (GPX)", "–", "✓", "✓"),
         ("Add a route to your ride (GPX, Strava, RouteYou)", "–", "–", "✓"), ("Weather at the start", "✓", "✓", "✓"),
         ("Weather along the route with charts", "–", "–", "✓"), ("Ride chat", "✓", "✓", "✓"),
         ("Create and manage your own club", "–", "–", "up to 30 members")],
    apple="Payments and subscriptions go through the App Store or Google Play. To stop or change one: on your iPhone or iPad, Settings › your name › Subscriptions; on Android, Google Play › your profile picture › Payments & subscriptions › Subscriptions.",
    c_h="A question, a problem or an idea?", c_p="Email us and we'll get back to you as soon as we can.",
    del_h="Delete your account",
    del_acc='In the app: <strong>Profile › Delete account</strong>. Without the app: email <a href="mailto:{mail}">{mail}</a> from your account\'s email address and ask us to delete your account. We do so within a month and confirm by email.',
    del_list=["<strong>Deleted:</strong> your login, your profile (name, alias, email, address, coordinates), your profile photo, your devices and notification preferences, your club and team memberships, your subscription records with us and your sign-ups for upcoming rides.",
              "<strong>Cancelled:</strong> upcoming rides you planned; the riders are notified.",
              "<strong>Kept, without your name</strong> (as \"Deleted member\"): past rides, participations and chat messages, so the history of the others stays correct.",
              "You cancel your subscription yourself with Apple or in Google Play; deleting your account does not stop the payment."], read_priv='Read the <a href="{privacy}">privacy policy</a>.',
),
"fr": dict(
    html_lang="fr", title="OCG — Open Cycling Group · rouler ensemble, sans prise de tête",
    desc="OCG est une app pour rouler ensemble : trouver et planifier des sorties, clubs et équipes, un calendrier des randonnées et la météo le long de votre parcours.",
    nav_how="Comment ça marche", nav_together="Ensemble", nav_org="Organisateurs", nav_plans="Niveaux", nav_goodies="Shop", nav_support="Support",
    soon="Sur l'App Store et Google Play", store_pre="Bientôt sur l'", store_live="Télécharger dans l'", store_live_android="Disponible sur", store_pre_android="Bientôt sur",
    hero_h1='Rouler ensemble, <span>sans prise de tête</span>',
    hero_lead="Trouvez une sortie près de chez vous, planifiez la vôtre et mettez-vous d'accord avec ceux qui roulent avec vous. OCG rassemble cyclistes, clubs et groupes, sur iPhone, iPad et Android.",
    hero_cta1="Comment ça marche", hero_cta2="Pour les organisateurs", follow_us="Suivez-nous",
    how_eyebrow="Comment ça marche", how_h2="De la sortie trouvée au départ en groupe",
    steps=[("Trouvez une sortie", "L'écran d'accueil montre les sorties près de chez vous et celles de vos clubs. Le calendrier reprend aussi les randonnées du calendrier fédéral."),
           ("Participez", "Ouvrez une sortie : organisateur, distance, allure, départ et météo. Touchez <em>I'm in</em> et vous êtes sur la liste."),
           ("Mettez-vous d'accord", "Dans le chat de la sortie, réglez les détails avec tous les participants. Après la sortie, donnez-lui une note.")],
    tog_eyebrow="Ensemble", tog_h2="Le vélo, c'est mieux en groupe",
    tog_lead="OCG, ce sont les gens avec qui vous roulez : votre club, votre équipe et le groupe qui part dimanche.",
    feats=[("users", "Clubs", "Rejoignez un club et discutez dans le chat de groupe. Dans un club ambassadeur, vous roulez aussi en équipe."),
           ("chat", "Chat de sortie", "Des arrangements pratiques avec tous ceux qui se sont inscrits."),
           ("cal", "Un seul calendrier", "Sorties de cyclistes et de clubs et randonnées, par mois ou en liste, à filtrer par distance, type de sortie et organisation."),
           ("cloud", "Météo le long du parcours", "Température, vent et pluie au départ ; avec Rider+ aussi en route.")],
    photo_ph="📷 Une photo de sortie en groupe viendra ici",
    org_pill="Nouveau", org_eyebrow="Pour les organisateurs", org_h2="Vous organisez des sorties en groupe pour d'autres ?",
    org_p="Pour les professionnels qui développent des réseaux cyclistes et organisent des sorties en groupe : pour des entreprises, des équipes, des événements ou un groupe fixe de clients.",
    org_list=[("lock", "Privé", "Un club ambassadeur est masqué par défaut : sans le code, personne ne le voit."),
              ("key", "Code de groupe ou codes personnels", "Partagez un code de groupe avec tous, ou créez des codes personnels ; les participants installent l'app et saisissent le code."),
              ("route", "Plus pour vos participants", "Ils roulent gratuitement et reçoivent dans vos sorties votre parcours (GPX) et la météo le long du parcours."),
              ("shield", "Administrateurs et équipes", "Vous désignez des administrateurs qui planifient les sorties du club, chacune avec un accompagnateur. Travaillez en équipes, chacune avec un chef d'équipe et son propre chat.")],
    org_card_h="Devenez ambassadeur", org_card_p="Choisissez un forfait de démarrage dans la boutique : un club avec 50 seats. Vous recevez le code de forfait par e-mail et le saisissez dans l'app.",
    org_btn="Vers la boutique", org_subject="Ambassadeur OCG",
    plans_h2="Niveaux", plans_lead="Offre de lancement : inscrivez-vous avant le 1er mars 2027 et Rider+ est gratuit jusqu'à fin mars 2027. Ensuite, les nouveaux comptes reçoivent une période de bienvenue de 14 jours avec Rider+.",
    plans_plus="Tout ce qu'offre {}, plus :", plans_amb_btn="Vers la boutique",
    plans=[("Free Rider", ["Participation illimitée aux sorties", "Membre de clubs, avec chat de groupe et de sortie", "Parcours sur la carte, dénivelé et météo au départ"]),
           ("Rider", ["Planifier vos propres sorties : 5 par semaine, jusqu'à 20 participants", "Télécharger le parcours (GPX)"]),
           ("Rider+", ["Sorties et participants illimités", "Ajouter un parcours GPX à votre sortie", "Météo le long du parcours avec graphiques", "Votre propre club (personal club) jusqu'à 30 membres, ouvert ou sur invitation avec un code personnel"]),
           ("Ambassadeur", ["Forfait de démarrage : un club avec 50 seats, 96,80 € TVA incl. pour un an", "Seats, clubs et équipes en plus s'achètent séparément dans la boutique", "Un code de groupe ou des codes personnels ; vos membres voient tout dans vos sorties de club comme avec Rider+"])],
    plans_note='Les prix sont indiqués dans l\'app. Paiements et abonnements passent par l\'App Store ou Google Play. <a href="{support}#abonnements">Comparer toutes les fonctions</a>',
    gt_eyebrow="OCG Goodies", gt_h2="Sjoepapkes : des bouchons de valve qui ont du caractère",
    gt_p="Des bouchons de valve imprimés en 3D : maillots aux couleurs belges, smileys et plus encore. Désormais en vente dans la boutique OCG ; le merchandising OCG suivra plus tard.",
    gt_btn="Voir la boutique",
    ss_eyebrow="Nouveau : la boutique OCG", ss_h="Sjoepapkes — des bouchons de valve qui ont du caractère",
    ss_p="Maillots, smileys et emoji pour votre valve. 1 pour 7,50 € · 4 pour 20 € · 8 pour 32 € · livraison en Belgique incluse.",
    ss_btn="Voir la boutique",
    f_tag="Rouler ensemble, sans prise de tête.", f_app="L'app", f_more="Plus", f_privacy="Confidentialité",
    f_legal="OCG est une app de Triple Solutions BV · numéro d'entreprise 0788.708.285",
    g_title="OCG Shop — Sjoepapkes et merchandising OCG", g_desc="Sjoepapkes : des bouchons de valve imprimés en 3D pour valves Presta et Schrader. Livraison incluse en Belgique, gratuite ailleurs dans l'UE dès 40 €.",
    g_pill="Shop", g_h1="OCG Shop",
    g_lead="De petites choses pour ceux qui aiment rouler : les bouchons de valve Sjoepapkes, et bientôt le merchandising OCG.",
    perks=["Livraison incluse en Belgique", "Imprimé en 3D en Belgique", "Livraison aussi dans toute l'UE", "Paiement par Bancontact"],
    chips=["Tout", "Sjoepapkes", "Merchandising"], chips_label="Afficher",
    sj_lead="Des bouchons de valve imprimés en 3D, pour valves Presta et Schrader. Donnez à votre vélo un visage bien à lui.",
    deal="Plus vous en prenez, moins c'est cher — mélangez à votre guise", tier_tpl="{n} pour {p}",
    per_unit="/ pièce", on_request="Prix sur demande", custom_pill="Sur mesure", card_go="Voir {}", custom_go="Demander un prix pour {}",
    merch_eyebrow="Merchandising", merch_h2="Merchandising OCG", merch_lead="Une petite collection avec le logo OCG. Nous vous préviendrons dès qu'elle sera disponible.",
    merch_card_h="Bientôt", merch_card_p="Envie d'être le premier informé ?", shop_btn="Tenez-moi au courant", shop_subject="Merchandising OCG",
    b2b_h="Vous commandez pour un club ou une entreprise ?", b2b_p="Dans le panier, cochez \"Commander en tant qu'entreprise ou club\" et indiquez votre numéro de TVA ; le nom se saisit au moment de payer. Vous recevrez une facture au nom de votre organisation.", b2b_btn="En savoir plus sur les clubs",
    # ambassadeurspakketten (22/12)
    # binnenkort-stand (22/12)
    soon_tag='Bientôt',
    soon_h='La boutique OCG ouvre bientôt',
    soon_p='Vous pouvez déjà tout consulter ; les commandes ouvriront avec la boutique. Des questions ? Écrivez à info@opencyclinggroup.com.',
    soon_sj='Les Sjoepapkes seront bientôt en vente.', valve_off='Pas encore disponible', notify_txt='{v} n\'est pas encore disponible.', notify_model='{m} n\'est pas encore disponible.', cart_gone="{p} n'est pas disponible et a été retiré de votre panier.", stock_max='{p} : plus que {n} en stock.', notify_go='Prévenez-moi quand ce sera prêt', notify_subj='Prévenez-moi : {p} pour {v}', notify_body='Prévenez-moi quand {p} pour valves {v} sera disponible.',
    soon_pk="Les forfaits ambassadeur seront en vente dès la sortie de la nouvelle version de l'app OCG.",
    soon_btn='Bientôt en vente',
    gt_p_soon='Des bouchons de valve imprimés en 3D : maillots aux couleurs belges, smileys et plus encore. Bientôt en vente dans la boutique OCG ; le merchandising OCG suivra plus tard.',
    org_card_h_soon='Devenez ambassadeur',
    org_card_p_soon='Les forfaits ambassadeur seront bientôt en vente dans la boutique OCG. Vous voulez commencer dès maintenant ? Contactez-nous.',
    org_btn_soon='Nous contacter',
    org_link_soon='Voir les forfaits',
    pk_chip="Ambassadeur", pk_eyebrow="Pour les clubs et organisateurs", pk_h2="Ambassadeur", pk_lead="Lancez ou prolongez votre club ambassadeur dans OCG. Vous recevez un code de forfait par e-mail ; le premier se saisit dans l'app, ensuite aussi dans la gestion.", pk_beheer='Déjà ambassadeur ? Gérez aussi vos seats, codes de forfait et membres sur votre ordinateur : <a href="{account}">Mon compte › Gestion pour les ambassadeurs</a>.', pk_mail="Votre code de forfait arrive en quelques minutes dans un e-mail séparé d'OCG. Pas d'e-mail après 5 minutes ? Regardez dans vos courriers indésirables. Saisissez-le dans les 14 jours ; votre forfait court un an à partir de la saisie.", pk_incl="TVA incl.", pk_from="à partir de", pk_crumb="Ambassadeur", pk_cart="Les codes de forfait arrivent par e-mail, quelques minutes après le paiement. Rien reçu ? Regardez dans vos courriers indésirables.",
    pk_req_amb="Il vous faut Rider+ pour saisir votre forfait de démarrage. Rider+ doit rester actif tant que vos clubs le sont.", pk_req_other="Ne fonctionne qu'après votre forfait de démarrage Ambassadeur, et pour celui-ci il vous faut Rider+.",
    pk_terms_h="Comment fonctionnent les forfaits", pk_terms=[("Forfait de démarrage", "votre première étape : 1 club avec 50 seats. Ensuite, vous ajoutez des clubs, des équipes et des seats."), ("Seat", "un membre dans un club ambassadeur, pour une année de club. Qui rejoint le club utilise un seat ; il ne revient pas quand le membre part."), ("Shared", "vos seats qui ne sont encore liés à aucun club. Vous les donnez plus tard au club qui en a besoin.")],
    crumbs="Fil d'Ariane", qty_lbl="Quantité", valve_lbl="Valve", add_btn="Ajouter au panier", unit1="bouchon", unitN="bouchons", per_piece="pièce",
    less="Moins", more="Plus", photos="Photos", photo_n="Photo {}",
    facts=["Livraison incluse en Belgique, gratuite dès 40 € ailleurs dans l'UE", "Imprimé à la commande, en Belgique chez vous en 2 à 4 jours", "Mélangez à votre guise : la remise s'applique à tout votre panier"],
    cart="Panier", close="Fermer", empty="Votre panier est vide.", to_shop="Voir la boutique", discount="Remise sur quantité", ship="Livraison (Belgique)", ship_eu="Hors de Belgique : 10 €, gratuite dès 40 €. Le montant exact s'affiche au paiement.", free="Incluse",
    total="Total (TVA comprise)", qty_total="{n} {unit} : {p} · {u} la pièce", qty_cart="Avec les {c} de votre panier : {n} bouchons pour {p}.", biz_h="Commander en tant qu'entreprise ou club", biz_p="Indiquez ci-dessous votre numéro de TVA ou d'entreprise. Le nom de votre entreprise ou club se saisit au moment de payer.", vat_lbl="Numéro de TVA ou d'entreprise", vat_err="Ce numéro de TVA ne semble pas correct. Utilisez le format BE0123456789.", account="Mon compte", ac_title='Mon compte — OCG', ac_desc='Vos commandes dans l’OCG Shop, ou la gestion de vos clubs ambassadeur.', ac_h1='Mon compte', ac_lead='Vos commandes dans la boutique, ou la gestion de vos clubs ambassadeur.', ac_shop_pill='OCG Shop', ac_shop_h='Mes commandes', ac_shop_p='Vos commandes et vos adresses. Vous vous connectez avec votre adresse e-mail et un code reçu par e-mail.', ac_btn='Vers mon compte boutique', ac_mail="Utilisez l'adresse e-mail de votre commande.", ac_beh_pill='Pour les ambassadeurs', ac_beh_h='Gestion pour les ambassadeurs', ac_beh_p="Pour les propriétaires et administrateurs d'un club ambassadeur : places, codes de forfait, membres, codes d'invitation et équipes, sur votre ordinateur.", ac_beh_btn='Vers la gestion', ac_beh_login="Connectez-vous avec votre compte OCG, le même que dans l'app.", ac_app="On devient ambassadeur dans l'app OCG : saisissez votre premier code de forfait sous <strong>Clubs › « Toetreden met code »</strong> (« Join with code » en anglais). Ensuite, vous pouvez aussi continuer dans la gestion. Les codes de forfait arrivent par e-mail.", ac_shopify="Votre compte boutique et votre compte OCG sont distincts. La connexion à la boutique se fait sur la page sécurisée de Shopify, la plateforme derrière l'OCG Shop.",
    checkout="Passer commande", pay="Paiement sécurisé par Bancontact ou carte", checkout_soon="Le paiement en ligne arrive bientôt.", checkout_busy="Un instant, vous allez vers la page de paiement sécurisée…", checkout_err="Le paiement n'a pas abouti. Réessayez ou écrivez à info@opencyclinggroup.com.", remove="Supprimer",
    hint="Encore {k} {unit} et vous payez {p} par bouchon", hint_ship="", hint_best="{p} par bouchon, notre prix le plus bas.", big_order="Besoin de plus de {n} bouchons ? Contactez-nous à info@opencyclinggroup.com pour une grosse commande.",
    s_title="OCG — Support et guide", s_desc="Questions fréquentes, guide, niveaux et contact pour l'app OCG.",
    s_h1="Support", s_lead="Questions fréquentes, guide, niveaux et contact.", s_faq="Questions fréquentes", s_contact="Contact",
    cl_title="OCG — Clubs", cl_desc="Comment créer un club dans OCG, inviter des membres et travailler avec des administrateurs et des équipes.",
    cl_nav="Clubs", cl_h1="Clubs", cl_lead="Comment créer un club, inviter vos membres et travailler avec des administrateurs et des équipes.",
    cl_intro="OCG connaît deux sortes de clubs : un personal club pour votre propre groupe, et un club ambassadeur pour les clubs et organisations, avec des équipes. Tout le monde peut être membre, quel que soit le niveau. Créer un personal club demande Rider+.",
    cl_more='Vous créez ou gérez un club ? Lisez <a href="{clubs}">le guide des clubs</a>.',
    rel_nav="Nouveautés", rel_title="OCG — Nouveautés", rel_desc="Les nouveautés de chaque version de l'app OCG.",
    rel_h1="Nouveautés", rel_lead="Ce qui a changé pour vous dans chaque version de l'app.",
    rel=[("1.5.0", "décembre 2026", "iOS et Android", [
            "<strong>Type de sortie :</strong> choisissez route, gravel, VTT ou autre. Filtrez le calendrier par type, distance et organisation, et choisissez jusqu'où chercher autour de votre adresse.",
            "<strong>Créer une sortie va plus vite :</strong> la distance, la vitesse et les participants sont des cartes côte à côte, réglables avec les flèches.",
            "<strong>Utiliser ma position :</strong> remplissez le départ, votre adresse ou le lieu de départ de votre club avec votre position actuelle et déplacez l'épingle si nécessaire. OCG ne suit pas votre position.",
            "<strong>Votre adresse</strong> dans votre profil se cherche et se choisit dans une liste, pour qu'elle soit toujours au bon endroit sur la carte.",
            "<strong>Votre point de départ</strong> s'affiche ou se masque sur la carte d'une sortie, aussi pour les sorties fédérales.",
            "<strong>Votre période de bienvenue ou votre cadeau se termine ?</strong> L'accueil indique jusqu'à quand et comment continuer.",
            "<strong>Statistiques plus justes :</strong> les sorties annulées ne comptent plus.",
            "<strong>Niveaux :</strong> avec Free Rider, vous participez à toutes les sorties ; planifier vos propres sorties et télécharger des parcours se fait à partir de Rider.",
            "<strong>Votre propre club avec Rider+ :</strong> toujours trouvable, ouvert ou sur invitation avec un code personnel que vous partagez vous-même.",
            "<strong>Clubs :</strong> le propriétaire désigne des administrateurs, qui planifient les sorties du club, chacune avec un accompagnateur. Les équipes sont réservées aux clubs ambassadeur.",
            "<strong>Parcours depuis RouteYou :</strong> partagez un parcours de l'app RouteYou vers OCG, téléchargez-le en GPX et la sortie est remplie pour vous.",
            "<strong>OCG fonctionne désormais aussi sur iPad.</strong>"]),
         ("1.4.0", "décembre 2026", "iOS et Android", [
            "<strong>Parcours depuis Strava :</strong> partagez un parcours de Strava vers OCG, ou collez le lien en créant une sortie. Connectez-vous une fois à Strava, touchez « Exporter GPX » et la sortie est remplie pour vous. Vous pouvez toujours choisir un fichier GPX de Garmin ou Komoot.",
            "<strong>Dénivelé</strong> sur la carte de sortie et dans le détail ; avec Rider+, aussi le profil d'altitude du parcours.",
            "<strong>Sur la carte de sortie,</strong> vous voyez à quelle distance et dans quelle direction se trouve le départ depuis votre adresse.",
            "<strong>Thème clair ou sombre,</strong> au choix.",
            "<strong>L'accueil est plus clair :</strong> d'abord une sortie par rubrique, touchez le titre pour tout voir.",
            "<strong>Évaluer une sortie</strong> se fait d'une touche sur les étoiles ; l'heure de départ se choisit par 5 minutes.",
            "<strong>Profil et réglages</strong> ont été revus. Sur Android, vous choisissez aussi la langue de l'app."]),
         ("1.2.0", "11 décembre 2026", "iOS et Android", [
            "<strong>Désormais sur Android :</strong> OCG est sur Google Play, avec les mêmes fonctions que sur iPhone.",
            "<strong>Ajouter des parcours :</strong> exportez votre parcours en fichier GPX depuis Strava (sur le site web), Garmin ou Komoot et ouvrez-le avec OCG, ou choisissez-le en créant une sortie. Le titre, la distance et le départ viennent du parcours, et le rythme aussi si le parcours contient des temps. Ajouter un parcours demande Rider+.",
            "<strong>Un seul abonnement :</strong> votre abonnement est lié à votre compte. Payé sur Google Play ? Il vaut aussi sur votre iPhone ; vous le gérez dans Google Play."]),
         ("1.1.0", "décembre 2026", "iOS", [
            "<strong>Calendrier :</strong> une seule liste continue à faire défiler. Filtrez par distance ; les sorties d'un même jour sont triées de la plus proche à la plus éloignée.",
            "<strong>Niveau ambassadeur :</strong> pour les organisateurs. Clubs et sorties privés, accessibles avec un seul code ; vos participants roulent avec les fonctions Rider+.",
            "<strong>Notifications :</strong> après l'inscription, vous voyez d'abord à quoi sert chaque notification, et vous choisissez ce que vous voulez recevoir.",
            "<strong>Créer une sortie</strong> se fait désormais avec le + dans la barre d'onglets, où vous choisissez aussi le club et l'équipe.",
            "<strong>Free Rider</strong> peut désormais aussi télécharger le parcours d'une sortie (GPX)."]),
         ("1.0", "30 novembre 2026", "iOS", [
            "Première version dans l'App Store, en Europe.",
            "Les sorties et le calendrier, les clubs et équipes avec chat de groupe, le chat de sortie et la météo au départ."])],
    cl=[("Créer un club", ["Allez dans <em>Clubs</em> et touchez <em>Create club</em>. Donnez-lui un nom et une courte description.",
                           "Un personal club est toujours visible dans la recherche.",
                           "<strong>Accès :</strong> sur invitation (par défaut) ou ouvert, tout le monde peut alors rejoindre d'une seule touche.",
                           "<strong>Lieu de départ :</strong> tapez une adresse ou touchez <em>Use my location</em>, et déplacez l'épingle si nécessaire.",
                           "Vous pouvez avoir un seul personal club. Un club ambassadeur se crée en tant qu'ambassadeur : voir <a href=\"index-fr.html#organisatoren\">Pour les organisateurs</a>."]),
        ("Inviter des membres", ["Touchez le ticket sur la page du club et choisissez <em>Make a personal code</em>. Chaque code fonctionne une fois et reste valable 7 jours. Partagez ou copiez le code.",
                                 "Le nouveau membre va dans <em>Clubs</em>, touche <em>Join with code</em> et saisit le code.",
                                 "Si votre club est sur invitation, les cyclistes peuvent aussi demander l'accès. Vous les acceptez ou refusez dans <em>Access requests</em>.",
                                 "Un club ouvert se rejoint d'une seule touche.",
                                 "Votre club compte jusqu'à 30 membres, vous compris. Au-delà, créez un club ambassadeur : le forfait de démarrage est un club avec 50 seats, 96,80 € TVA incl. pour un an.",
                                 "Un club ambassadeur a en plus un code de groupe pour tous."]),
        ("Administrateurs et sorties du club", ["Le propriétaire nomme des membres administrateurs. Dans un personal club, un Free Rider ne peut pas être administrateur.",
                                                "Les administrateurs créent des codes, traitent les demandes et peuvent retirer des membres ; dans un club ambassadeur, ils gèrent aussi les équipes.",
                                                "Le propriétaire et les administrateurs planifient les sorties du club : choisissez le club en créant la sortie. Un simple membre ne planifie pas de sortie de club.",
                                                "Pour chaque sortie de club, vous choisissez un accompagnateur : vous-même par défaut, ou le propriétaire, un administrateur ou (dans un club ambassadeur) un chef d'équipe.",
                                                "Les sorties de club ne comptent pas dans vos sorties perso par semaine. Dans un personal club actif, le nombre de participants n'est pas limité."]),
        ("Les équipes d'un club ambassadeur", ["Les équipes n'existent que dans un club ambassadeur. Un administrateur crée les équipes, jusqu'à 5 en standard, avec un nom et une vitesse moyenne.",
                                               "Les membres rejoignent et quittent eux-mêmes les équipes sur la page du club.",
                                               "Le propriétaire désigne un ou plusieurs chefs d'équipe par équipe ; une personne dirige au plus une équipe.",
                                               "Un chef d'équipe planifie les sorties de son équipe. Seuls les membres de l'équipe peuvent s'y inscrire.",
                                               "Chaque équipe a son propre chat, en plus du chat de groupe du club."]),
        ("Les seats d'un club ambassadeur", ["<strong>Un seat</strong> est le droit d'un membre de faire partie d'un club ambassadeur pendant une année de club. Un forfait de démarrage donne 1 club avec 50 seats ; les seats en plus s'achètent dans la boutique.",
                                           "<strong>Un seat ne compte que quand quelqu'un devient vraiment membre :</strong> avec un code, via un club ouvert ou une demande acceptée. Créer ou partager un code ne coûte rien. Le propriétaire ne prend pas de seat ; les administrateurs et les chefs d'équipe, oui.",
                                           "Un seat utilisé ne revient pas quand le membre part. Qui revient dans la même année de club garde son seat. Membre de deux clubs, c'est deux seats.",
                                           "<strong>Les seats du club</strong> sont liés à un seul club. Ils expirent avec le club à la date du club, ne passent pas à l'année de club suivante et ne peuvent pas revenir dans Shared.",
                                           "<strong>Shared</strong>, ce sont vos seats qui ne sont encore liés à aucun club. Ils restent valables un an à partir de la saisie du code de forfait, tant qu'ils ne sont pas utilisés. Shared donne toujours d'abord ce qui expire en premier.",
                                           "<strong>Quand les seats du club sont épuisés,</strong> vous choisissez ce qui se passe : <em>automatiquement depuis Shared</em>, <em>manuel</em> (un administrateur confirme chaque demande) ou <em>non</em> (le club est complet).",
                                           "<strong>Renouveler</strong> est possible à partir de 30 jours avant la date du club, dans l'app via <em>Club settings › Renew</em>. Vous choisissez qui renouvelle ; chaque membre renouvelé prend un seat pour la nouvelle année de club. Il vous faut un club dans votre stock et assez de seats : un club jusqu'à 50 membres se renouvelle ainsi à chaque fois avec un forfait de démarrage.",
                                           "<strong>Notre conseil :</strong> gardez les seats en plus dans Shared et réglez le club sur <em>automatiquement depuis Shared</em>. Ainsi chaque club prend ce dont il a besoin, et vous ne perdez pas de seats à une date de club."], "seats"),
        ("Propriétaire et mode repos", ["Le propriétaire peut céder le club à un membre Rider+ qui n'a pas encore de personal club. Ce n'est qu'ensuite qu'il peut quitter le club.",
                                        "Seul le propriétaire peut supprimer le club. Les sorties et le chat disparaissent alors pour tous les membres. C'est définitif.",
                                        "Un personal club reste actif tant que son propriétaire a Rider+, et encore 14 jours après. Il passe ensuite en mode repos : le club continue de fonctionner, mais personne de nouveau ne peut le rejoindre. Un membre Rider+ peut alors reprendre le club et le réactiver."])],
    s_guide="Guide",
    guide=[("Compte et profil.", "Créez un compte avec votre e-mail et un mot de passe d'au moins 8 caractères, avec lettres et chiffres. Indiquez votre alias et cherchez votre adresse : choisissez-la dans la liste, ou touchez <em>Use my location</em>. Choisissez deux rayons : le <em>rayon local</em> pour les sorties proches sur l'écran d'accueil, le <em>rayon étendu</em> pour voir dans le calendrier quels départs sont proches (en vert). Dans le calendrier, vous filtrez sur les deux."),
           ("Trouver une sortie.", "<em>Home</em> affiche vos prochaines sorties, celles de vos clubs et les sorties proches. Le <em>Calendar</em> montre tout par mois, avec des filtres par distance (local, étendu ou sans rayon), type de sortie (route, gravel, VTT, autre) et organisation (individuelle, club ou fédération)."),
           ("Participer.", "Ouvrez une sortie pour voir l'organisateur, la distance, l'allure et la durée, le départ et la météo. Touchez <em>I'm in</em>. Vous pouvez vous désinscrire jusqu'au départ."),
           ("Planifier une sortie.", "À partir de Rider : touchez le <strong>+</strong> jaune en bas. Choisissez le type de sortie et indiquez un titre, le départ (ou <em>Use my location</em>), la distance et l'allure. Avec Rider+, ajoutez un parcours : un fichier GPX, ou partagé depuis Strava ou RouteYou. La distance et la durée sont alors calculées."),
           ("Se mettre d'accord.", "Une fois inscrit, ouvrez le <em>chat de la sortie</em> avec le bouton jaune à côté de l'organisateur. Il se ferme 4 heures après l'arrivée prévue."),
           ("Après la sortie.", "Vous pouvez noter la sortie jusqu'à 24 heures après l'arrivée. Votre commentaire n'est visible que par l'organisateur et, pour une sortie de club, par l'accompagnateur ; les autres voient la moyenne."),
           ("Clubs.", "Sous <em>Clubs</em>, cherchez un club et demandez l'accès, ou rejoignez-le avec un code. Avec Rider+, créez votre propre club et invitez des membres.")],
    faq=[("Pourquoi ne puis-je pas planifier de sortie en Free Rider ?", "Avec Free Rider, vous participez à toutes les sorties. Planifier vos propres sorties et télécharger des parcours se fait à partir de Rider. Dans un club ambassadeur, les administrateurs et les chefs d'équipe planifient aussi des sorties sans abonnement propre."),
         ("Qui planifie les sorties de mon club ?", "Le propriétaire et les administrateurs, pour tout le club. Dans un club ambassadeur, un chef d'équipe planifie aussi les sorties de son équipe. Pour chaque sortie de club, vous choisissez un accompagnateur. Un simple membre ne planifie pas de sortie de club."),
         ("Où sont les équipes de mon club ?", "Les équipes n'existent que dans un club ambassadeur. Dans un personal club, les équipes ont disparu ; leurs sorties sont devenues des sorties pour tout le club."),
         ("Quand est-ce que j'utilise un seat ?", "Seulement quand quelqu'un devient vraiment membre de votre club ambassadeur. Créer ou partager un code ne coûte rien, et le propriétaire ne prend pas de seat. Un seat utilisé ne revient pas quand le membre part. Plus d'infos dans <a href=\"{clubs}\">Les seats d'un club ambassadeur</a>."),
         ("Quelle est la différence entre Shared et les seats du club ?", "Les seats du club sont liés à un seul club et expirent à la date du club. Les seats dans Shared ne sont encore liés à aucun club et restent valables un an à partir de la saisie. Gardez les seats en plus dans Shared et réglez le club sur <em>automatiquement depuis Shared</em> : il en prend alors lui-même quand il a besoin d'un seat."),
         ("Comment renouveler mon club ambassadeur ?", "À partir de 30 jours avant la date du club, dans l'app via <em>Club settings › Renew</em>. Vous choisissez qui renouvelle. Un club jusqu'à 50 membres se renouvelle avec un nouveau forfait de démarrage. Les seats de l'année de club précédente ne sont pas repris."),
         ("OCG suit-il ma position ?", "Non. Votre position n'est demandée que lorsque vous touchez <em>Use my location</em>, une seule fois, pour remplir un départ, votre adresse ou le lieu de départ de votre club. Les sorties proches et votre point de départ sur la carte viennent de l'adresse de votre profil."),
         ("Comment mettre un parcours de RouteYou ou Strava dans une sortie ?", "Partagez le parcours depuis l'app RouteYou ou Strava vers OCG. Dans RouteYou, téléchargez le parcours en GPX ; dans Strava, connectez-vous une fois et touchez « Exporter GPX ». La sortie est remplie pour vous. RouteYou ne transmet pas de vitesse : indiquez-la vous-même. Ajouter un parcours demande Rider+, ou d'être administrateur d'un club ambassadeur pour une sortie de ce club."),
         ("OCG fonctionne-t-il sur iPad ?", "Oui, depuis la version 1.5, avec le même compte que sur votre iPhone."),
         ("Que se passe-t-il après l'offre de lancement ?", "Qui s'inscrit avant le 1er mars 2027 a Rider+ gratuitement jusqu'à fin mars 2027. Rien ne se renouvelle tout seul : si vous ne choisissez pas d'abonnement, vous continuez en Free Rider et ne payez rien. L'accueil indique jusqu'à quand court votre Rider+ et comment continuer ; vous choisissez un abonnement dans <em>Profile › Subscription</em>. Un personal club reste actif encore 14 jours après la fin de votre Rider+. À partir du 1er mars 2027, les nouveaux comptes reçoivent une période de bienvenue de 14 jours avec Rider+.")],
    pw="Mot de passe oublié ? Touchez <em>Forgot password?</em> sur l'écran de connexion : vous recevez un code à 8 chiffres par e-mail.",
    s_plans="Niveaux",
    cmp_head=["Fonction", "Free Rider", "Rider", "Rider+"],
    cmp=[("Participer aux sorties", "illimité", "illimité", "illimité"), ("Clubs et chat de groupe", "✓", "✓", "✓"),
         ("Sorties perso par semaine", "–", "5", "illimité"), ("Participants par sortie", "–", "jusqu'à 20", "illimité"),
         ("Voir le parcours sur la carte", "✓", "✓", "✓"), ("Dénivelé", "✓", "✓", "✓"), ("Profil d'altitude", "–", "–", "✓"), ("Télécharger le parcours (GPX)", "–", "✓", "✓"),
         ("Ajouter un parcours à la sortie (GPX, Strava, RouteYou)", "–", "–", "✓"), ("Météo au départ", "✓", "✓", "✓"),
         ("Météo le long du parcours avec graphiques", "–", "–", "✓"), ("Chat de sortie", "✓", "✓", "✓"),
         ("Créer et gérer votre propre club", "–", "–", "jusqu'à 30 membres")],
    apple="Paiements et abonnements passent par l'App Store ou Google Play. Pour arrêter ou modifier un abonnement : sur iPhone ou iPad, Réglages › votre nom › Abonnements ; sur Android, Google Play › votre photo de profil › Paiements et abonnements › Abonnements.",
    c_h="Une question, un problème ou une idée ?", c_p="Écrivez-nous, nous répondons dès que possible.",
    del_h="Supprimer votre compte",
    del_acc='Dans l\'app : <strong>Profil › Supprimer le compte</strong>. Sans l\'app : écrivez à <a href="mailto:{mail}">{mail}</a> depuis l\'adresse e-mail de votre compte et demandez la suppression de votre compte. Nous le faisons dans le mois et vous le confirmons par e-mail.',
    del_list=["<strong>Supprimé :</strong> votre connexion, votre profil (nom, alias, e-mail, adresse, coordonnées), votre photo de profil, vos appareils et préférences de notification, vos adhésions aux clubs et équipes, vos données d'abonnement chez nous et vos inscriptions aux sorties à venir.",
              "<strong>Annulé :</strong> les sorties à venir que vous aviez planifiées ; les participants sont prévenus.",
              "<strong>Conservé, sans votre nom</strong> (comme « Membre supprimé ») : sorties passées, participations et messages de chat, pour que l'historique des autres reste correct.",
              "Vous arrêtez votre abonnement vous-même chez Apple ou dans Google Play ; supprimer votre compte n'arrête pas le paiement."], read_priv='Lisez aussi la <a href="{privacy}">politique de confidentialité</a> (en anglais).',
    fr_note="L'app est disponible en néerlandais et en anglais ; les libellés en italique sont ceux de la version anglaise.",
),
}
ANCHOR_PLANS = {"nl": "abonnementen", "en": "subscriptions", "fr": "abonnements"}


# ------------------------------------------------------------------ BOUWSTENEN
# Verkoopvoorwaarden (bron: _build/legal/voorwaarden.<lang>.md) en het akkoord voor pakketcodes in het mandje.
TERMS_TXT = {
    "nl": dict(tv_nav="Verkoopvoorwaarden", tv_title="OCG — Verkoopvoorwaarden",
               tv_desc="Verkoopvoorwaarden, herroeping en verzending van de OCG Shop.",
               tv_h1="Verkoopvoorwaarden", tv_lead="Voor bestellingen in de OCG Shop · laatst bijgewerkt op 23 december 2026",
               tv_priv="privacybeleid",
               consent='Ik vraag om de pakketcodes meteen na de betaling te ontvangen en weet dat ik daardoor mijn herroepingsrecht voor de codes verlies.',
               consent_err="Vink eerst aan dat je de pakketcodes meteen wil ontvangen.",
               terms_note='Door af te rekenen aanvaard je de <a href="{url}">verkoopvoorwaarden</a>.'),
    "en": dict(tv_nav="Terms of sale", tv_title="OCG — Terms of sale",
               tv_desc="Terms of sale, withdrawal and shipping of the OCG Shop.",
               tv_h1="Terms of sale", tv_lead="For orders in the OCG Shop · last updated 23 December 2026",
               tv_priv="privacy policy",
               consent="I ask to receive the package codes right after payment and understand that I thereby lose my right of withdrawal for the codes.",
               consent_err="First tick that you want to receive the package codes right away.",
               terms_note='By checking out you accept the <a href="{url}">terms of sale</a>.'),
    "fr": dict(tv_nav="Conditions de vente", tv_title="OCG — Conditions de vente",
               tv_desc="Conditions de vente, rétractation et livraison de l'OCG Shop.",
               tv_h1="Conditions de vente", tv_lead="Pour les commandes dans l'OCG Shop · dernière mise à jour le 23 décembre 2026",
               tv_priv="politique de confidentialité",
               consent="Je demande à recevoir les codes de forfait juste après le paiement et je sais que je perds ainsi mon droit de rétractation pour ces codes.",
               consent_err="Cochez d'abord que vous voulez recevoir les codes de forfait tout de suite.",
               terms_note='En passant commande, vous acceptez les <a href="{url}">conditions de vente</a>.'),
}
for _l, _d in TERMS_TXT.items():
    T[_l].update(_d)


def md_html(src, lang):
    """Kleine markdown-omzetting voor de voorwaarden: ##, ###, lijsten met '- ', alinea's, **vet**, e-mail als link.
    Een alinea met enkel korte regels (adresblok) houdt zijn regeleinden."""
    import html as _h
    def inline(s):
        s = _h.escape(s, quote=False)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = s.replace(MAIL, f'<a href="mailto:{MAIL}">{MAIL}</a>')
        priv = T[lang]["tv_priv"]
        return s.replace(f" {priv}.", f' <a href="{PRIVACY[lang]}">{priv}</a>.')
    out, para, items = [], [], []
    def flush():
        nonlocal para, items
        if para:
            sep = "<br>" if max(len(x) for x in para) < 60 and len(para) > 1 else " "
            out.append("<p>" + sep.join(inline(x) for x in para) + "</p>"); para = []
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(x)}</li>" for x in items) + "</ul>"); items = []
    for raw in src.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush(); continue
        if line.startswith("### "):
            flush(); out.append(f"<h3>{inline(line[4:])}</h3>")
        elif line.startswith("## "):
            flush(); out.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("- "):
            if para: flush()
            items.append(line[2:].strip())
        elif line.startswith("  ") and items:
            items[-1] += " " + line.strip()
        else:
            if items: flush()
            para.append(line.strip())
    flush()
    return "\n".join(out)


def head(t, title, desc, page, lang):
    alts = "\n".join(f'<link rel="alternate" hreflang="{l}" href="{lang_href(page, l)}">' for l in page_langs(page))
    return f'''<!DOCTYPE html>
<html lang="{t['html_lang']}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{desc}">
{alts}
<link rel="icon" type="image/png" href="favicon.png">
<link rel="apple-touch-icon" href="ocg-icon.png">
<link rel="stylesheet" href="site.css?v={asset_version('site.css')}">
</head>
<body>
'''


def nav(t, page, lang):
    home = page_file("index", lang)
    def a(href, label, cls=""):
        return f'<a href="{href}" class="{cls}">{label}</a>'
    links = [
        a(page_file("goodies", lang), t["nav_goodies"], "active" if page == "goodies" or page.startswith("shop-") else ""),
        a(f"{home}#hoe", t["nav_how"], "hide-sm"),
        a(f"{home}#organisatoren", t["nav_org"], "hide-sm"),
        a(f"{home}#{ANCHOR_PLANS[lang]}", t["nav_plans"], "hide-sm"),
        a(page_file("support", lang), t["nav_support"], "active" if page == "support" else ""),
    ]
    langs = "".join(f'<a href="{lang_href(page, l)}" class="{"active" if l == lang else ""}" hreflang="{l}">{l.upper()}</a>' for l in page_langs(page))
    # Klantaccount van Shopify (bestellingen, adressen; inloggen met een code per mail). Enkel als de shop open is.
    acct = "" if not OPEN_ANY else f'<a class="acct-btn{" active" if page == "account" else ""}" href="{page_file("account", lang)}" aria-label="{t["account"]}" title="{t["account"]}">{ICON["user"]}</a>'
    # Winkelmandje-knop op elke pagina; shop.js vult de teller en opent de lade.
    cart = "" if not OPEN_ANY else (f'<button type="button" class="cart-btn" data-cart-open aria-controls="cart" aria-expanded="false" aria-label="{t["cart"]}">'
            f'{ICON["bag"]}<b data-cart-badge aria-hidden="true">0</b></button>')
    return f'''<header class="nav">
  <div class="wrap">
    <a class="nav-logo" href="{home}"><img src="brand/ocg-logo-horizontal.svg" alt="OCG — Open Cycling Group" width="112" height="34"></a>
    <nav class="nav-links">{"".join(links)}</nav>
    <div class="lang">{langs}</div>
    {acct}{cart}
  </div>
</header>
'''


def shop_data(lang):
    """Gegevens voor shop.js, in de taal van de pagina. Het mandje bewaart enkel id's (product, ventiel,
    model, aantal), zodat het over pagina's en talen heen werkt; namen komen telkens uit deze blok."""
    t = T[lang]
    keys = ["cart", "empty", "remove", "less", "more", "unit1", "unitN", "free", "hint", "hint_ship", "hint_best", "checkout_soon",
            "checkout_busy", "checkout_err", "vat_err", "consent_err", "qty_total", "qty_cart",
            "big_order", "valve_off", "notify_txt", "notify_model", "notify_go", "notify_subj", "notify_body", "cart_gone", "stock_max"]
    data = {
        "lang": lang,
        "staffel": SHOP["staffel"],
        "bigOrder": SHOP.get("groot_vanaf"),
        "verzending": SHOP["verzending"],
        "valves": {v["id"]: {"name": v["naam"][lang], "color": v["kleur"]} for v in VALVES},
        "products": {p["id"]: {"name": p["naam"][lang], "img": img_src(p["fotos"][0]), "url": page_file(p["pagina"], lang),
                               "price": p["prijs"], "models": {m["id"]: m["naam"][lang] for m in p.get("modellen", [])}}
                     for p in PRODUCTS if not p.get("op_maat")},
        "t": {k: t[k] for k in keys},
        # Shopify Storefront API (publiek token): shop.js maakt er bij "Afrekenen" een cart mee aan.
        "sf": SHOPIFY["storefront"],
        "mail": MAIL,
    }
    for p in PRODUCTS:
        if not p.get("op_maat"):
            data["products"][p["id"]].update(variants=p["_variants"], modelAttr=p["_model_attr"], valvesOff=p["_valves_off"],
                                             avail=p["_avail"], label=(p.get("model_label") or {}).get(lang, ""))
    for p in PAKKETTEN:
        data["products"][p["id"]] = {
            "kind": "pakket", "name": p["kaart_naam"][lang], "sub": p["kort"][lang], "img": "assets/img/pakket.svg",
            "url": page_file(p["pagina"], lang), "price": p["prijs"],
            "models": {m["id"]: m["naam"][lang] for m in p.get("modellen", [])},
            "prices": {m["id"]: m["prijs"] for m in p.get("modellen", [])},
            "variants": p["_variants"], "modelAttr": p["_model_attr"], "avail": p["_avail"]}
    # Niet-uitvoerbare JSON-blok (geen inline script); "</" ontsnappen zodat de blok niet vroegtijdig sluit.
    return '<script type="application/json" id="shop-data">' + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>"


def cart_drawer(t, lang):
    """Lade van het winkelmandje (verborgen tot ze geopend wordt). Afrekenen: shop.js maakt een Shopify-cart aan."""
    return f'''<div class="shade" data-cart-close hidden></div>
<aside class="drawer" id="cart" role="dialog" aria-modal="true" aria-labelledby="cart-title" tabindex="-1" hidden>
  <header><h2 id="cart-title">{t['cart']} (<span data-cart-count>0</span>)</h2><button type="button" class="drawer-x" data-cart-close aria-label="{t['close']}">×</button></header>
  <div class="drawer-body">
    <ul class="cart-lines" data-cart-lines></ul>
    <div class="cart-empty" data-cart-empty><p>{t['empty']}</p><a class="btn btn-ghost" href="{page_file('goodies', lang)}">{t['to_shop']}</a></div>
    <p class="saving" data-cart-hint hidden></p>
    <p class="cart-pkt" data-cart-pkt hidden>{t['pk_cart']}</p>
  </div>
  <div class="foot" data-cart-foot hidden>
    <div class="sum" data-cart-discount-row hidden><span>{t['discount']}</span><span data-cart-discount></span></div>
    <div class="sum" data-cart-ship-row><span>{t['ship']}</span><span data-cart-ship></span></div>
    <p class="ship-eu" data-cart-ship-eu>{t['ship_eu']}</p>
    <div class="sum total"><span>{t['total']}</span><span data-cart-total></span></div>
    <label class="biz"><input type="checkbox" data-cart-biz><span class="box" aria-hidden="true"></span><span><b>{t['biz_h']}</b><br>{t['biz_p']}</span></label>
    <div class="biz-vat" data-cart-vat-row hidden><label for="cart-vat-{lang}">{t['vat_lbl']}</label><input id="cart-vat-{lang}" data-cart-vat type="text" inputmode="text" autocomplete="off" autocapitalize="characters" spellcheck="false" maxlength="20" placeholder="BE0123456789"></div>
    <label class="biz consent" data-cart-consent-row hidden><input type="checkbox" data-cart-consent autocomplete="off"><span class="box" aria-hidden="true"></span><span>{t['consent']}</span></label>
    <button type="button" class="btn btn-primary" data-cart-checkout>{t['checkout']}</button>
    <p class="checkout-msg" data-cart-msg role="status"></p>
    <p class="pay">{t['pay']}</p>
    <p class="pay terms-note">{t['terms_note'].format(url=page_file('voorwaarden', lang))}</p>
  </div>
</aside>
'''


def footer(t, lang):
    home = page_file("index", lang)
    return f'''<footer>
  <div class="wrap">
    <div>
      <img src="brand/ocg-logo-horizontal.svg" alt="OCG" width="112" height="34">
      <p>{t['f_tag']}</p>
      {stores(t, dark=True)}
      <p><a href="mailto:{MAIL}">{MAIL}</a></p>
    </div>
    <div>
      <h4>{t['f_app']}</h4>
      <ul>
        <li><a href="{home}#hoe">{t['nav_how']}</a></li>
        <li><a href="{home}#organisatoren">{t['nav_org']}</a></li>
        <li><a href="{home}#{ANCHOR_PLANS[lang]}">{t['nav_plans']}</a></li>
        <li><a href="{page_file('clubs', lang)}">{t['cl_nav']}</a></li>
      </ul>
    </div>
    <div>
      <h4>{t['f_more']}</h4>
      <ul>
        <li><a href="{page_file('goodies', lang)}">{t['nav_goodies']}</a></li>
        {f'<li><a href="{page_file("account", lang)}">{t["account"]}</a></li>' if OPEN_ANY else ""}
        <li><a href="{page_file('support', lang)}">{t['nav_support']}</a></li>
        <li><a href="{page_file('nieuw', lang)}">{t['rel_nav']}</a></li>
        <li><a href="{PRIVACY[lang]}">{t['f_privacy']}</a></li>
        <li><a href="{page_file('voorwaarden', lang)}">{t['tv_nav']}</a></li>
        {"".join(f'<li><a href="{u}" target="_blank" rel="noopener">{n}</a></li>' for n, u in SOCIAL)}
      </ul>
    </div>
    <p class="legal">{t['f_legal']}</p>
  </div>
</footer>
<script>
  // Fade-in bij scrollen; zonder JS of IntersectionObserver blijft alles gewoon zichtbaar.
  (function () {{
    var els = document.querySelectorAll('.reveal');
    if (!('IntersectionObserver' in window)) {{ els.forEach(function (e) {{ e.classList.add('in'); }}); return; }}
    var io = new IntersectionObserver(function (entries) {{
      entries.forEach(function (en) {{ if (en.isIntersecting) {{ en.target.classList.add('in'); io.unobserve(en.target); }} }});
    }}, {{ threshold: 0.12 }});
    els.forEach(function (e) {{ io.observe(e); }});
  }})();
</script>
{cart_drawer(t, lang)}{shop_data(lang)}
<script src="shop.js?v={asset_version('shop.js')}" defer></script>
</body>
</html>
'''


# Winkelknoppen. Zolang er geen link is, zijn het placeholders ("binnenkort").
# Na de release: zet de URL hieronder; dan worden het gewone links zonder "binnenkort".
# Sociale media in de footer (kolom "Meer"). Een kanaal toevoegen = een regel hier.
SOCIAL = [
    ("Facebook", "https://www.facebook.com/profile.php?id=61596866230776"),
    ("Instagram", "https://www.instagram.com/open_cyclinggroup"),
    ("Strava", "https://www.strava.com/clubs/opencyclinggroup"),
]

STORE_URL = {"ios": "https://apps.apple.com/be/app/ocg-open-cycling-group/id6839540200", "android": "https://play.google.com/store/apps/details?id=com.opencyclinggroup.ocg"}
APPLE_SVG = '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M18.71 19.5c-.83 1.24-1.71 2.45-3.05 2.47-1.34.03-1.77-.79-3.29-.79-1.53 0-2 .77-3.27.82-1.31.05-2.3-1.32-3.14-2.53C4.25 17 2.94 12.45 4.7 9.39c.87-1.52 2.43-2.48 4.12-2.51 1.28-.02 2.5.87 3.29.87.78 0 2.26-1.07 3.8-.91.65.03 2.47.26 3.64 1.98-.09.06-2.17 1.28-2.15 3.81.03 3.02 2.65 4.03 2.68 4.04-.03.07-.42 1.44-1.38 2.83M13 3.5c.73-.83 1.94-1.46 2.94-1.5.13 1.17-.34 2.35-1.04 3.19-.69.85-1.83 1.51-2.95 1.42-.15-1.15.41-2.35 1.05-3.11z"/></svg>'
PLAY_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 2.8v18.4c0 .5.5.8.9.6L21 12.6c.4-.2.4-.9 0-1.1L4.9 2.2c-.4-.2-.9.1-.9.6z" fill="currentColor"/></svg>'


SOCIAL_SVG = {
    "Facebook": '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M22 12a10 10 0 1 0-11.56 9.88v-6.99H7.9V12h2.54V9.8c0-2.5 1.49-3.89 3.78-3.89 1.09 0 2.24.2 2.24.2v2.46h-1.26c-1.24 0-1.63.77-1.63 1.56V12h2.78l-.44 2.89h-2.34v6.99A10 10 0 0 0 22 12z"/></svg>',
    "Instagram": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.5" cy="6.5" r="1" fill="currentColor" stroke="none"/></svg>',
    "Strava": '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M15.39 17.94l-2.09-4.12h-3.06L15.39 24l5.15-10.18h-3.07M10.46 0l-7 13.83h4.17l2.83-5.6 2.84 5.6h4.17z"/></svg>',
}


def follow(t):
    links = "".join(f'<a href="{u}" target="_blank" rel="noopener">{SOCIAL_SVG.get(n, "")}<span>{n}</span></a>' for n, u in SOCIAL)
    return f'<div class="follow"><span class="follow-label">{t["follow_us"]}</span>{links}</div>'


def stores(t, dark=False):
    out = []
    for key, svg, pre_key, live_key, name in (("ios", APPLE_SVG, "store_pre", "store_live", "App Store"),
                                              ("android", PLAY_SVG, "store_pre_android", "store_live_android", "Google Play")):
        url = STORE_URL[key]
        inner = f'{svg}<span><small>{t[pre_key] if not url else t[live_key]}</small>{name}</span>'
        if url:
            out.append(f'<a class="store" href="{url}" target="_blank" rel="noopener">{inner}</a>')
        else:
            out.append(f'<span class="store is-soon" aria-disabled="true">{inner}</span>')
    return f'<div class="stores{" on-dark" if dark else ""}">' + "".join(out) + "</div>"


def phone(src, alt, cls=""):
    return f'<div class="phone {cls}"><img src="assets/img/{src}" alt="{alt}" loading="lazy" width="560" height="1217"></div>'


# ------------------------------------------------------------------ PAGINA'S
# Nieuwsstrook op de home (bron: _build/nieuws.json). Enkel items die op de builddatum gelden; nieuws vóór tips.
# NIEUWS_DATUM=JJJJ-MM-DD om te zien hoe de strook er op een andere dag uitziet.
with open(os.path.join(ROOT, "_build", "nieuws.json"), encoding="utf-8") as f:
    NIEUWS = json.load(f)
NIEUWS_LABEL = {"nl": ("Nieuws en tips", "Nieuw", "Tip"),
                "en": ("News and tips", "New", "Tip"),
                "fr": ("Nouveautés et astuces", "Nouveau", "Astuce")}


def nieuws_items(dag=None):
    dag = dag or os.environ.get("NIEUWS_DATUM") or datetime.date.today().isoformat()
    geldig = [i for i in NIEUWS["items"] if i["vanaf"] <= dag and (not i.get("tot") or dag <= i["tot"])]
    for i in geldig:
        if i.get("soort") not in ("nieuws", "tip"):
            raise SystemExit(f"nieuws.json: onbekende soort bij {i['id']}")
        for lang in LANGS:
            if not all(i.get(lang, {}).get(k) for k in ("titel", "tekst", "knop")):
                raise SystemExit(f"nieuws.json: {i['id']} mist titel, tekst of knop in {lang}")
    nieuws = sorted((i for i in geldig if i["soort"] == "nieuws"), key=lambda i: i["vanaf"], reverse=True)
    tips = [i for i in geldig if i["soort"] == "tip"]
    return (nieuws + tips)[:NIEUWS.get("max", 3)]


def nieuws_link(link, lang):
    if link in ("appstore", "playstore"):
        return STORE_URL["ios" if link == "appstore" else "android"], True
    if link.startswith("https://"):
        return link, True
    page, _, anchor = link.partition("#")
    return page_file(page, lang) + (f"#{anchor}" if anchor else ""), False


def nieuws_strip(lang):
    items = nieuws_items()
    if not items:
        return ""
    kop, lbl_new, lbl_tip = NIEUWS_LABEL[lang]
    cards = ""
    for i in items:
        txt = i[lang]
        href, extern = nieuws_link(i["link"], lang)
        rel = ' target="_blank" rel="noopener"' if extern else ""
        soort = "new" if i["soort"] == "nieuws" else "tip"
        cards += (f'<a class="news-card {soort} reveal" href="{html.escape(href)}"{rel}>'
                  f'<span class="news-tag">{lbl_new if soort == "new" else lbl_tip}</span>'
                  f'<h3>{html.escape(txt["titel"])}</h3><p>{html.escape(txt["tekst"])}</p>'
                  f'<span class="news-go">{html.escape(txt["knop"])}{ICON["arrow"]}</span></a>')
    return f'''
<section class="news-wrap" aria-labelledby="news-h-{lang}">
  <div class="wrap">
    <p class="eyebrow" id="news-h-{lang}">{kop}</p>
    <div class="news-grid">{cards}</div>
  </div>
</section>
'''


def home(lang):
    t = T[lang]
    support = page_file("support", lang)
    steps = "".join(f'<div class="step reveal"><h3>{h}</h3><p>{p}</p></div>' for h, p in t["steps"])
    feats = "".join(f'<li><span class="ico">{ICON[i]}</span><div><strong>{h}</strong><span>{p}</span></div></li>' for i, h, p in t["feats"])
    org = "".join(f'<li><span class="ico">{ICON[i]}</span><div><strong>{h}</strong><span>{p}</span></div></li>' for i, h, p in t["org_list"])
    # Ambassadeur koop je in de shop (22/12). Zolang de pakketten dicht zijn: contactmail + link naar de shop.
    shop_amb = page_file("goodies", lang) + "#pakketten"
    mail_org = f'mailto:{MAIL}?subject={t["org_subject"].replace(" ", "%20")}'
    if OPEN_PK:
        amb_btn = f'<a class="btn btn-primary" href="{shop_amb}">{ICON["bag"]}{t["plans_amb_btn"]}</a>'
        org_card = (f'<h3>{t["org_card_h"]}</h3><p>{t["org_card_p"]}</p>'
                    f'<a class="btn btn-yellow" href="{shop_amb}">{ICON["bag"]}{t["org_btn"]}</a>')
    else:
        amb_btn = f'<a class="btn btn-primary" href="{mail_org}">{ICON["mail"]}{t["org_btn_soon"]}</a>'
        org_card = (f'<h3>{t["org_card_h_soon"]}</h3><p>{t["org_card_p_soon"]}</p>'
                    f'<a class="btn btn-yellow" href="{mail_org}">{ICON["mail"]}{t["org_btn_soon"]}</a>'
                    f'<p class="org-link"><a href="{shop_amb}">{t["org_link_soon"]} →</a></p>')
    plan_cls = {2: " featured", 3: " amb"}
    plans = ""
    for k, (n, items) in enumerate(t["plans"]):
        base = f'<p class="plan-base">{t["plans_plus"].format(t["plans"][k - 1][0])}</p>' if k else ""
        btn = amb_btn if k == 3 else ""
        plans += f'<div class="plan{plan_cls.get(k, "")} reveal"><h3>{n}</h3>{base}<ul>{"".join(f"<li>{x}</li>" for x in items)}</ul>{btn}</div>'
    return head(t, t["title"], t["desc"], "index", lang) + nav(t, "index", lang) + f'''
<main>
<section class="hero">
  <div class="wrap">
    <div class="hero-text">
      <span class="pill">{t['soon']}</span>
      <h1>{t['hero_h1']}</h1>
      <p class="lead">{t['hero_lead']}</p>
      <div class="hero-ctas">
        <a class="btn btn-primary" href="#hoe">{t['hero_cta1']}</a>
        <a class="btn btn-ghost" href="#organisatoren">{t['hero_cta2']}</a>
      </div>
      {stores(t)}
      {follow(t)}
    </div>
    <div class="hero-brand">
      <img src="ocg-icon.png" alt="" width="96" height="96">
      <div><span class="hb-name">OCG</span><span class="hb-sub">Open Cycling Group</span></div>
    </div>
    <div class="hero-phones" aria-hidden="true">
      {phone("app-home.jpg", "", "p1")}
      {phone("app-ride.jpg", "", "p2")}
    </div>
  </div>
</section>
{nieuws_strip(lang)}
<section class="shop-strip-wrap" aria-label="{t['ss_eyebrow']}">
  <div class="wrap">
    <a class="shop-strip reveal" href="{page_file('goodies', lang)}">
      <img src="assets/img/sjoepapkes-jersey.jpg" alt="" width="1100" height="825" loading="lazy">
      <div class="shop-strip-text">
        <p class="eyebrow">{t['ss_eyebrow']}</p>
        <h2>{t['ss_h']}</h2>
        <p>{t['ss_p']}</p>
      </div>
      <span class="btn btn-primary">{t['ss_btn']}{ICON['arrow']}</span>
    </a>
  </div>
</section>

<section id="hoe">
  <div class="wrap">
    <div class="section-head center reveal">
      <p class="eyebrow">{t['how_eyebrow']}</p>
      <h2>{t['how_h2']}</h2>
    </div>
    <div class="steps">{steps}</div>
  </div>
</section>

<section id="samen" class="alt">
  <div class="wrap">
    <div class="split">
      <div class="reveal">
        <p class="eyebrow">{t['tog_eyebrow']}</p>
        <h2>{t['tog_h2']}</h2>
        <p class="lead">{t['tog_lead']}</p>
        <ul class="feature-list">{feats}</ul>
      </div>
      <div class="split-media media-duo reveal">
        {phone("app-club.jpg", t['feats'][0][1])}
        {phone("app-chat.jpg", t['feats'][1][1])}
      </div>
    </div>
    <!-- PLACEHOLDER (tijdelijk verborgen): foto van een groepsrit (assets/img/groepsrit.jpg).
         Terugzetten: <div class="photo-placeholder reveal">{{t['photo_ph']}}</div> of een <img>. -->
  </div>
</section>

<section id="organisatoren">
  <div class="wrap">
    <div class="org reveal">
      <div>
        <span class="pill">{t['org_pill']}</span>
        <p class="eyebrow" style="margin-top:18px">{t['org_eyebrow']}</p>
        <h2>{t['org_h2']}</h2>
        <p>{t['org_p']}</p>
        <ul class="org-feats">{org}</ul>
      </div>
      <div class="org-card">
        {org_card}
      </div>
    </div>
  </div>
</section>

<section id="{ANCHOR_PLANS[lang]}" class="alt">
  <div class="wrap">
    <div class="section-head center reveal">
      <h2>{t['plans_h2']}</h2>
      <p class="lead">{t['plans_lead']}</p>
    </div>
    <div class="plans">{plans}</div>
    <p class="plans-note">{t['plans_note'].format(support=support)}</p>
  </div>
</section>

<section id="goodies">
  <div class="wrap">
    <div class="goodies-teaser">
      <div class="photo reveal"><img src="assets/img/sjoepapkes-jerseys.jpg" alt="Sjoepapkes" loading="lazy" width="1100" height="825"></div>
      <div class="reveal">
        <p class="eyebrow">{t['gt_eyebrow']}</p>
        <h2>{t['gt_h2']}</h2>
        <p class="lead" style="margin-bottom:24px">{t['gt_p'] if OPEN_SJ else t['gt_p_soon']}</p>
        <a class="btn btn-primary" href="{page_file('goodies', lang)}">{t['gt_btn']}{ICON['arrow']}</a>
      </div>
    </div>
  </div>
</section>
</main>
''' + footer(t, lang)


def esc(x):
    return html.escape(x, quote=True)


def valve_chips(lang, on, off=()):
    t = T[lang]
    return '<div class="valves">' + "".join(
        f'<span class="vt off" data-v="{v["id"]}" style="--c:{v["kleur"]}" title="{esc(t["valve_off"])}">{v["naam"][lang]}'
        f'<span class="sr-only"> ({t["valve_off"]})</span></span>' if v["id"] in off else
        f'<span class="vt" data-v="{v["id"]}" style="--c:{v["kleur"]}">{v["naam"][lang]}</span>' for v in VALVES if v["id"] in on) + "</div>"


def unit(t, n):
    return t["unit1"] if n == 1 else t["unitN"]


def goodies(lang):
    """Shoppagina. Bestandsnaam blijft goodies(-en|-fr).html: externe domeinen verwijzen naar /goodies."""
    t = T[lang]
    perks = "".join(f'<span><i aria-hidden="true">✓</i>{x}</span>' for x in t["perks"])
    chips = "".join(
        f'<button type="button" class="chip{" on" if k == 0 else ""}" data-filter="{cat}" aria-pressed="{"true" if k == 0 else "false"}">{label}</button>'
        for k, (cat, label) in enumerate(zip(("all", "sjoepapkes", "pakketten", "merch"), t["chips"][:2] + [t["pk_chip"]] + t["chips"][2:])))
    tiers = "".join(f'<span>{t["tier_tpl"].format(n=n, p=money(tier_price(n), lang, short=True))}</span>' for n in SHOP["tegels"])
    cards = ""
    for pr in PRODUCTS:
        name = pr["naam"][lang]
        pos = f' style="object-position:{pr["kaart_pos"]}"' if pr.get("kaart_pos") else ""
        img = f'<img src="{img_src(pr["fotos"][0])}" alt="" loading="lazy" width="1100" height="825"{pos}>'
        if pr.get("op_maat"):
            href = f'mailto:{MAIL}?subject={pr["mail_onderwerp"][lang].replace(" ", "%20")}'
            cards += (f'<article class="shop-card"><div class="img">{img}<span class="pill">{t["custom_pill"]}</span></div>'
                      f'<div class="body"><h3><a class="stretch" href="{href}" aria-label="{esc(t["custom_go"].format(name))}">{name}</a></h3>'
                      f'<p class="sub">{pr["kort"][lang]}</p>'
                      f'<div class="row"><span class="price"><small>{t["on_request"]}</small></span><span class="add" aria-hidden="true">{ICON["arrow"]}</span></div></div></article>')
        else:
            href = page_file(pr["pagina"], lang)
            none = OPEN_SJ and set(pr["_valves"]) <= set(pr["_valves_off"])
            tag = (f'<span class="soon-tag" data-none{"" if none else " hidden"}>{t["valve_off"]}</span>' if OPEN_SJ else "")
            cards += (f'<article class="shop-card" data-card="{pr["id"]}"><div class="img">{img}</div>'
                      f'<div class="body"><h3><a class="stretch" href="{href}">{name}</a></h3>'
                      f'<p class="sub">{pr["kort"][lang]}</p>{valve_chips(lang, pr["_valves"], pr["_valves_off"])}'
                      f'<div class="row"><span class="price">{money(pr["prijs"], lang)} <small>{t["per_unit"]}</small></span>'
                      f'{tag}{add_or_soon(OPEN_SJ, t).replace(" aria-hidden", " hidden aria-hidden", 1) if none else add_or_soon(OPEN_SJ, t)}</div></div></article>')
    merch_mail = f'mailto:{MAIL}?subject={t["shop_subject"].replace(" ", "%20")}'
    return head(t, t["g_title"], t["g_desc"], "goodies", lang) + nav(t, "goodies", lang) + f'''
<main>
<section class="page-hero shop-hero">
  <div class="wrap">
    <span class="pill soft">{t['g_pill']}</span>
    <h1>{t['g_h1']}</h1>
    <p class="lead">{t['g_lead']}</p>
    <div class="perks">{perks}</div>
    {"" if OPEN_ANY else f'<div class="soon-banner"><strong>{t["soon_h"]}</strong><span>{t["soon_p"]}</span></div>'}
  </div>
</section>

<section class="alt shop">
  <div class="wrap">
    <div class="chips" role="group" aria-label="{t['chips_label']}">{chips}</div>

    <div id="sjoepapkes" data-cat="sjoepapkes">
      <div class="shop-head">
        <img src="assets/img/sjoepapkes-logo-transparant.png" alt="Sjoepapkes — Your bike. Your vibe." width="552" height="191">
        <p class="lead">{t['sj_lead']}</p>
      </div>
      <div class="deal"><strong>{t['deal']}</strong><div class="tiers">{tiers}</div></div>
      <div class="shop-grid">{cards}</div>
    </div>

    {pakket_section(lang)}

    <div id="merch" data-cat="merch">
      <div class="section-head shop-merch-head">
        <p class="eyebrow">{t['merch_eyebrow']}</p>
        <h2>{t['merch_h2']}</h2>
        <p class="lead">{t['merch_lead']}</p>
      </div>
      <!-- Nog geen merchandise gekozen (webshop-plan, par. 2): één neutrale kaart, geen voorbeeldproducten. -->
      <div class="shop-grid">
        <article class="shop-card soon">
          <div class="img"><img src="brand/ocg-mark.svg" alt="" width="72" height="72"></div>
          <div class="body"><h3>{t['merch_card_h']}</h3><p class="sub">{t['merch_card_p']}</p>
            <div class="row"><a class="pill soft" href="{merch_mail}">{t['shop_btn']}</a></div></div>
        </article>
      </div>
    </div>

    <div class="b2b">
      <div class="ico">{ICON['building']}</div>
      <div><h3>{t['b2b_h']}</h3><p>{t['b2b_p']}</p></div>
      <a class="btn btn-yellow" href="{page_file('clubs', lang)}">{t['b2b_btn']}</a>
    </div>
  </div>
</section>
</main>
''' + footer(t, lang)


def add_or_soon(is_open, t):
    """Plusknop op een kaart, of het label "binnenkort" als dat onderdeel nog niet te koop is."""
    if is_open:
        return f'<span class="add" aria-hidden="true">{ICON["plus"]}</span>'
    return f'<span class="soon-tag">{t["soon_tag"]}</span>'


def buy_block(is_open, t, note, total=False):
    """Aantal + koopknop, of een uitgeschakelde knop met uitleg als het onderdeel dicht is.
    total: regel met de prijs voor het gekozen aantal (shop.js vult ze; Sjoepapkes, staffel over het hele mandje)."""
    if is_open:
        tot = '\n        <p class="qty-total" data-qty-total aria-live="polite"></p>' if total else ""
        return f'''<div class="buy">
          <div class="qty"><button type="button" data-step="-1" aria-label="{t['less']}">−</button><input type="number" name="qty" value="1" min="1" max="99" inputmode="numeric" aria-label="{t['qty_lbl']}"><button type="button" data-step="1" aria-label="{t['more']}">+</button></div>
          <button type="submit" class="btn btn-yellow" data-add>{ICON['bag']}{t['add_btn']}</button>
        </div>{tot}'''
    return f'''<input type="hidden" name="qty" value="1">
        <div class="buy"><button type="button" class="btn btn-soon" disabled>{t['soon_btn']}</button></div>
        <p class="soon-note">{note}</p>'''


def pkt_face(pk, lang, big=False):
    """Beeld van een pakket: het gezicht van de codemail (merkgids §8), navy met gele lijn en een codekaartje."""
    return (f'<div class="pkt-face{" big" if big else ""}" aria-hidden="true"><div class="pkt-bar"><b>OCG</b><span>Open Cycling Group</span></div>'
            f'<div class="pkt-code"><small>{pk["code_label"][lang]}</small><em>{pk["code_detail"][lang]}</em>'
            f'<code>PKT-•••••-•••••</code></div></div>')


def pkt_price(pk, lang):
    t = T[lang]
    if pk.get("modellen"):
        return f'<small>{t["pk_from"]}</small> {money(min(m["prijs"] for m in pk["modellen"]), lang)}'
    return f'{money(pk["prijs"], lang)} <small>{t["pk_incl"]}</small>'


def pkt_terms(t):
    """Zo werken pakketten: startpakket, seat en Shared in één zin elk (UI-audit 26/12, F12; docs/begrippen.md)."""
    rows = "".join(f'<p><b>{k}</b>: {v}</p>' for k, v in t["pk_terms"])
    return f'<div class="pkt-terms"><h3>{t["pk_terms_h"]}</h3>{rows}</div>'


def pakket_section(lang):
    """Ambassadeurspakketten op de shoppagina (render 22/12, goedgekeurd)."""
    if not PAKKETTEN:
        return ""
    t = T[lang]
    cards = "".join(
        f'<article class="shop-card pkt"><div class="img">{pkt_face(pk, lang)}</div>'
        f'<div class="body"><h3><a class="stretch" href="{page_file(pk["pagina"], lang)}">{pk["kaart_naam"][lang]}</a></h3>'
        f'<p class="sub">{pk["kort"][lang]}</p><div class="pkt-tags">{"".join(f"<span>{x}</span>" for x in pk["tags"][lang])}</div>'
        f'<div class="row"><span class="price">{pkt_price(pk, lang)}</span>{add_or_soon(OPEN_PK, t)}</div></div></article>'
        for pk in PAKKETTEN)
    return f'''<div id="pakketten" class="pkt-section" data-cat="pakketten">
      <div class="section-head shop-merch-head">
        <p class="eyebrow">{t['pk_eyebrow']}</p>
        <h2>{t['pk_h2']}</h2>
        <p class="lead">{t['pk_lead']}</p>
      </div>
      <div class="shop-grid">{cards}</div>
      {pkt_terms(t)}
      <p class="pkt-mail"><span aria-hidden="true">✉</span><span>{t['pk_mail']}</span></p>
      <p class="acct-note">{t['pk_beheer'].format(account=page_file('account', lang))}</p>
    </div>'''


def pakket(pk):
    """Productpagina van een ambassadeurspakket. Seats: één tegel per aantal, met de prijs erbij."""
    def build(lang):
        t = T[lang]
        name = pk["naam"][lang]
        shop = page_file("goodies", lang)
        models = ""
        if pk.get("modellen"):
            tiles = "".join(
                f'<label class="tile{" on" if k == 0 else ""}"><input type="radio" name="model" value="{m["id"]}" data-name="{esc(m["naam"][lang])}"{" checked" if k == 0 else ""}>'
                f'<b>{m["naam"][lang]}</b><span>{money(m["prijs"], lang)}</span></label>'
                for k, m in enumerate(pk["modellen"]))
            models = f'<fieldset><legend class="lbl">{pk["model_label"][lang]}</legend><div class="tiles">{tiles}</div></fieldset>'
        facts = "".join(f'<li><i aria-hidden="true">✓</i>{x}</li>' for x in pk["punten"][lang])
        return head(t, f"{name} · OCG Shop", pk["lead"][lang], pk["pagina"], lang) + nav(t, pk["pagina"], lang) + f'''
<main>
<div class="wrap">
  <nav class="crumbs" aria-label="{t['crumbs']}"><a href="{shop}">Shop</a> › <a href="{shop}#pakketten">{t['pk_crumb']}</a> › <span aria-current="page">{pk["kaart_naam"][lang]}</span></nav>
  <div class="pdp">
    <div class="pdp-media">
      <div class="main pkt-main">{pkt_face(pk, lang, big=True)}</div>
    </div>
    <div class="pdp-info">
      <span class="pill">OCG</span>
      <h1>{name}</h1>
      <p class="lead">{pk['lead'][lang]}</p>
      <p class="big">{pkt_price(pk, lang)}</p>
      <p class="pkt-req">{t['pk_req_amb'] if pk['id'] == 'ambassadeur' else t['pk_req_other']}</p>
      <form class="buy-form" data-product="{pk['id']}"{"" if OPEN_PK else " data-closed"}>
        {models}
        {buy_block(OPEN_PK, t, t['soon_pk'])}
      </form>
      <ul class="facts">{facts}</ul>
      {pkt_terms(t)}
    </div>
  </div>
</div>
</main>
''' + footer(t, lang)
    return build


def product(pr):
    """Productpagina van één Sjoepapke (niet voor 'op maat')."""
    def build(lang):
        t = T[lang]
        name = pr["naam"][lang]
        shop = page_file("goodies", lang)
        fotos = pr.get("thumbs") or pr["fotos"]
        thumbs = "".join(
            f'<button type="button" class="thumb{" on" if k == 0 else ""}" data-src="{img_src(f)}" aria-pressed="{"true" if k == 0 else "false"}" aria-label="{t["photo_n"].format(k + 1)}">'
            f'<img src="{img_src(f)}" alt="" loading="lazy" width="1100" height="825"></button>' for k, f in enumerate(fotos))
        tiles = ""
        for k, n in enumerate(SHOP["tegels"]):
            c = tier_price(n)
            sub = money(c, lang) if n == 1 else f'{money(c, lang, short=True)} · {money(unit_price(n), lang, short=True)} {t["per_piece"]}'
            tiles += (f'<label class="tile{" on" if k == 0 else ""}"><input type="radio" name="pack" value="{n}"{" checked" if k == 0 else ""}>'
                      f'<b>{n} {unit(t, n)}</b><span>{sub}</span></label>')
        off = pr["_valves_off"]
        shown = [v for v in VALVES if v["id"] in pr["_valves"]]
        first = next((v["id"] for v in shown if v["id"] not in off), None)
        valves = "".join(
            f'<label class="tile{" on" if v["id"] == first else ""}{" off" if v["id"] in off else ""}">'
            f'<input type="radio" name="valve" value="{v["id"]}"{" checked" if v["id"] == first else ""}{" disabled" if v["id"] in off else ""}>'
            f'<span class="dot" style="--c:{v["kleur"]}"></span><span><b>{v["naam"][lang]}</b>'
            f'<span data-sub="{esc(v["sub"][lang])}">{t["valve_off"] if v["id"] in off else v["sub"][lang]}</span></span></label>'
            for v in shown)
        # Bevroren ventiel: geen pre-bestelling, wel een mail "laat me weten" naar info@ (geen formulier, geen opslag).
        notify = ""
        for v in shown:
            if v["id"] in off:
                vn = v["naam"][lang]
                body = t["notify_body"].format(p=name, v=vn)
                if pr.get("model_label"):
                    body += "\n\n" + pr["model_label"][lang] + ": "
                href = (f'mailto:{MAIL}?subject={urllib.parse.quote(t["notify_subj"].format(p=name, v=vn))}'
                        f'&body={urllib.parse.quote(body)}')
                notify += f'<p class="notify">{t["notify_txt"].format(v=vn)} <a href="{esc(href)}">{t["notify_go"]}</a></p>'
        models = ""
        if pr.get("modellen"):
            sw = ""
            for k, m in enumerate(pr["modellen"]):
                mname = m["naam"][lang]
                inner = f'<img src="{img_src(m["foto"])}" alt="" width="1100" height="825">'
                src = f' data-src="{img_src(m["foto"])}"'
                sw += (f'<label class="sw{" on" if k == 0 else ""}" title="{esc(mname)}"><input type="radio" name="model" value="{m["id"]}" data-name="{esc(mname)}"{src}{" checked" if k == 0 else ""}>'
                       f'{inner}<span class="sr-only">{mname}</span></label>')
            colon = " : " if lang == "fr" else ": "
            chosen = f'{colon}<span data-model-name>{pr["modellen"][0]["naam"][lang]}</span>'
            models = (f'<fieldset><legend class="lbl">{pr["model_label"][lang]}{chosen}</legend>'
                      f'<div class="swatches">{sw}</div></fieldset>')
        facts = "".join(f'<li><i aria-hidden="true">✓</i>{x}</li>' for x in t["facts"])
        return head(t, f"{name} — Sjoepapkes · OCG Shop", pr["lang"][lang], pr["pagina"], lang) + nav(t, pr["pagina"], lang) + f'''
<main>
<div class="wrap">
  <nav class="crumbs" aria-label="{t['crumbs']}"><a href="{shop}">Shop</a> › <a href="{shop}#sjoepapkes">Sjoepapkes</a> › <span aria-current="page">{name}</span></nav>
  <div class="pdp">
    <div class="pdp-media">
      <div class="main"><img data-pdp-main src="{img_src(fotos[0])}" alt="{esc(name)}" width="1100" height="825"></div>
      <div class="thumbs" role="group" aria-label="{t['photos']}">{thumbs}</div>
    </div>
    <div class="pdp-info">
      <span class="pill">Sjoepapkes</span>
      <h1>{name}</h1>
      <p class="lead">{pr['lang'][lang]}</p>
      <p class="big">{money(pr['prijs'], lang)}</p>
      <form class="buy-form" data-product="{pr['id']}" data-name="{esc(name)}"{"" if OPEN_SJ else " data-closed"}>
        <fieldset><legend class="lbl">{t['qty_lbl']}</legend><div class="tiles">{tiles}</div></fieldset>
        <fieldset><legend class="lbl">{t['valve_lbl']}</legend><div class="valve-tiles">{valves}</div><div data-notify aria-live="polite">{notify}</div></fieldset>
        {models}
        {buy_block(OPEN_SJ, t, t['soon_sj'], total=True)}
      </form>
      <ul class="facts">{facts}</ul>
    </div>
  </div>
</div>
</main>
''' + footer(t, lang)
    return build


def support(lang):
    t = T[lang]
    guide = "".join(f"<li><strong>{h}</strong> {p}</li>" for h, p in t["guide"])
    thead = "".join(f"<th>{x}</th>" for x in t["cmp_head"])
    rows = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in t["cmp"])
    fr_note = f'<p style="color:var(--muted);font-size:.9rem">{t["fr_note"]}</p>' if "fr_note" in t else ""
    # FAQ (1.5): de app opent support.html zonder anker ("Bekijk de FAQ"), dus het blok staat bovenaan.
    seats = page_file('clubs', lang) + '#seats'
    faq = "".join(f'<h3 style="font-size:1.05rem;margin:22px 0 6px">{q}</h3><p>{a.replace("{clubs}", seats)}</p>' for q, a in t["faq"])
    guide_id = 'handleiding' if lang == 'nl' else 'guide'
    jump = " · ".join(f'<a href="#{a}">{l}</a>' for a, l in (("faq", t["s_faq"]), (guide_id, t["s_guide"]),
                                                             (ANCHOR_PLANS[lang], t["s_plans"]), ("contact", t["s_contact"]),
                                                             (ANCHOR_DELETE[lang], t["del_h"])))
    return head(t, t["s_title"], t["s_desc"], "support", lang) + nav(t, "support", lang) + f'''
<main>
<section class="page-hero">
  <div class="wrap">
    <h1>{t['s_h1']}</h1>
    <p class="lead">{t['s_lead']}</p>
    <p style="margin-top:14px">{jump}</p>
  </div>
</section>

<section class="alt">
  <div class="wrap doc">
    <h2 id="faq">{t['s_faq']}</h2>
    {faq}
    <h2 id="{guide_id}">{t['s_guide']}</h2>
    {fr_note}
    <ol>{guide}</ol>
    <p style="margin-top:16px">{t['cl_more'].format(clubs=page_file('clubs', lang))}</p>
    <p style="margin-top:16px;color:var(--muted)">{t['pw']}</p>

    <h2 id="{ANCHOR_PLANS[lang]}">{t['s_plans']}</h2>
    <div class="table-scroll"><table class="compare"><thead><tr>{thead}</tr></thead><tbody>{rows}</tbody></table></div>
    <p style="margin-top:14px;color:var(--muted)">{t['apple']}</p>

    <div id="contact" class="contact-card">
      <h2>{t['c_h']}</h2>
      <p>{t['c_p']}</p>
      <a class="btn btn-yellow" href="mailto:{MAIL}">{ICON['mail']}{MAIL}</a>
    </div>
    <h2 id="{ANCHOR_DELETE[lang]}" style="margin-top:32px">{t['del_h']}</h2>
    <p>{t['del_acc'].format(mail=MAIL)}</p>
    <ul>{"".join(f"<li>{x}</li>" for x in t['del_list'])}</ul>
    <p>{t['read_priv'].format(privacy=PRIVACY[lang])}</p>
  </div>
</section>
</main>
''' + footer(t, lang)


def clubs(lang):
    t = T[lang]
    # Een derde element in een sectie is het anker (bv. "seats", waar de FAQ naar linkt).
    blocks = "".join((f'<h2 id="{sec[2]}">' if len(sec) > 2 else "<h2>") + f"{sec[0]}</h2><ul>"
                     + "".join(f"<li>{x}</li>" for x in sec[1]) + "</ul>" for sec in t["cl"])
    fr_note = f'<p style="color:var(--muted);font-size:.9rem">{t["fr_note"]}</p>' if "fr_note" in t else ""
    return head(t, t["cl_title"], t["cl_desc"], "clubs", lang) + nav(t, "clubs", lang) + f'''
<main>
<section class="page-hero">
  <div class="wrap">
    <h1>{t['cl_h1']}</h1>
    <p class="lead">{t['cl_lead']}</p>
  </div>
</section>

<section class="alt">
  <div class="wrap doc">
    <p>{t['cl_intro']}</p>
    {fr_note}
    {blocks}
    <div id="contact" class="contact-card">
      <h2>{t['c_h']}</h2>
      <p>{t['c_p']}</p>
      <a class="btn btn-yellow" href="mailto:{MAIL}">{ICON['mail']}{MAIL}</a>
    </div>
  </div>
</section>
</main>
''' + footer(t, lang)


def nieuw(lang):
    t = T[lang]
    blocks = "".join(
        f'<h2>{ver} <span class="pill">{platform}</span></h2>'
        f'<p style="color:var(--muted);margin-top:-6px">{date}</p>'
        "<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>"
        for ver, date, platform, items in t["rel"])
    return head(t, t["rel_title"], t["rel_desc"], "nieuw", lang) + nav(t, "nieuw", lang) + f'''
<main>
<section class="page-hero">
  <div class="wrap">
    <h1>{t['rel_h1']}</h1>
    <p class="lead">{t['rel_lead']}</p>
  </div>
</section>

<section class="alt">
  <div class="wrap doc">
    {blocks}
  </div>
</section>
</main>
''' + footer(t, lang)


def voorwaarden(lang):
    t = T[lang]
    with open(os.path.join(ROOT, "_build", "legal", f"voorwaarden.{lang}.md"), encoding="utf-8") as fh:
        body = md_html(fh.read(), lang)
    return head(t, t["tv_title"], t["tv_desc"], "voorwaarden", lang) + nav(t, "voorwaarden", lang) + f'''
<main>
<section class="page-hero">
  <div class="wrap">
    <h1>{t['tv_h1']}</h1>
    <p class="lead">{t['tv_lead']}</p>
  </div>
</section>

<section class="alt">
  <div class="wrap doc terms">
    {body}
  </div>
</section>
</main>
''' + footer(t, lang)


def privacy(lang):
    """Privacyverklaring (nl, en) in het sitesjabloon. Tekst: _build/legal/privacy.<lang>.html, ongewijzigd."""
    t = T[lang]
    with open(os.path.join(ROOT, "_build", "legal", f"privacy.{lang}.html"), encoding="utf-8") as fh:
        src = fh.read()
    h1 = re.search(r"<!-- titel: (.*?) -->", src).group(1)
    date = re.search(r"<!-- datum: (.*?) -->", src).group(1)
    body = re.sub(r"<!-- (titel|datum): .*? -->\n", "", src)
    return head(t, f"{h1}", h1, "privacy", lang) + nav(t, "privacy", lang) + f'''
<main>
<section class="page-hero">
  <div class="wrap">
    <h1>{h1}</h1>
    <p class="lead">{date}</p>
  </div>
</section>

<section class="alt">
  <div class="wrap doc terms">
    {body}
  </div>
</section>
</main>
''' + footer(t, lang)


BEHEER_URL = "https://beheer.opencyclinggroup.com"


def account(lang):
    """Mijn account: keuze tussen het shopaccount (Shopify) en het Beheer voor ambassadeurs (OCG-login), render F1 (24/12)."""
    t = T[lang]
    return head(t, t["ac_title"], t["ac_desc"], "account", lang) + nav(t, "account", lang) + f'''
<main>
<section class="page-hero">
  <div class="wrap">
    <h1>{t['ac_h1']}</h1>
    <p class="lead">{t['ac_lead']}</p>
  </div>
</section>

<section class="alt">
  <div class="wrap acct acct-wide">
    <div class="acct-two">
      <div class="acct-card">
        <span class="pill soft">{t['ac_shop_pill']}</span>
        <b>{t['ac_shop_h']}</b>
        <span>{t['ac_shop_p']}</span>
        <a class="btn btn-primary" href="{account_url(lang)}" target="_blank" rel="noopener">{ICON['user']}{t['ac_btn']}</a>
        <small>{t['ac_mail']}</small>
      </div>
      <div class="acct-card acct-card-beheer">
        <span class="pill">{t['ac_beh_pill']}</span>
        <b>{t['ac_beh_h']}</b>
        <span>{t['ac_beh_p']}</span>
        <a class="btn btn-yellow" href="{BEHEER_URL}" target="_blank" rel="noopener">{t['ac_beh_btn']}</a>
        <small>{t['ac_beh_login']}</small>
      </div>
    </div>
    <p class="acct-note">{t['ac_app']}</p>
    <p class="acct-note small">{t['ac_shopify']}</p>
  </div>
</section>
</main>
''' + footer(t, lang)


# Universele links en app links (pakket 6 · A8, NV-50/NV-51 in de app-repo, 28/12): /j/{code} en /r/{rit} openen de
# OCG-app; zonder app toont _redirects (200) deze pagina. Eén pagina met drie talen: het script kiest de taal van de
# browser (Nederlands, Frans, anders Engels) en leest de code uit het pad. <base href="/">: de pagina staat op /j/… .
LINK_T = {
    "nl": dict(j_h="Je bent uitgenodigd voor een club in OCG",
               j_1="Installeer OCG:", j_2="Open OCG, ga naar <strong>Clubs › Toetreden met code</strong> en vul deze code in.",
               j_has="Heb je OCG al? Open deze link op je gsm: de app opent met de code ingevuld.",
               r_h="Deze rit staat in OCG",
               r_p="Installeer OCG om de rit te bekijken en mee te rijden. Heb je de app al? Open deze link op je gsm: de rit opent in de app.",
               home="Naar opencyclinggroup.com"),
    "en": dict(j_h="You are invited to a club in OCG",
               j_1="Install OCG:", j_2="Open OCG, go to <strong>Clubs › Join with code</strong> and enter this code.",
               j_has="Already have OCG? Open this link on your phone: the app opens with the code filled in.",
               r_h="This ride is in OCG",
               r_p="Install OCG to see the ride and ride along. Already have the app? Open this link on your phone: the ride opens in the app.",
               home="To opencyclinggroup.com"),
    "fr": dict(j_h="Vous êtes invité dans un club sur OCG",
               j_1="Installez OCG :", j_2="Ouvrez OCG, allez dans <strong>Clubs › « Toetreden met code »</strong> (« Join with code » en anglais) et saisissez ce code.",
               j_has="Vous avez déjà OCG ? Ouvrez ce lien sur votre téléphone : l'app s'ouvre avec le code rempli.",
               r_h="Cette sortie est sur OCG",
               r_p="Installez OCG pour voir la sortie et y participer. Vous avez déjà l'app ? Ouvrez ce lien sur votre téléphone : la sortie s'ouvre dans l'app.",
               home="Vers opencyclinggroup.com"),
}

LINK_SCRIPT = """(function () {
  var nav = (navigator.language || "").toLowerCase();
  var lang = nav.indexOf("nl") === 0 ? "nl" : nav.indexOf("fr") === 0 ? "fr" : "en";
  var parts = location.pathname.split("/").filter(Boolean);
  var kind = parts[0] === "j" ? "j" : "r";
  var code = kind === "j" ? decodeURIComponent(parts[1] || "").toUpperCase().replace(/[^A-Z0-9-]/g, "").slice(0, 15) : "";
  var block = document.querySelector('.link-lang[data-lang="' + lang + '"]');
  document.documentElement.lang = lang;
  block.hidden = false;
  block.querySelector(".link-" + kind).hidden = false;
  var shown = block.querySelector("[data-code]");
  if (shown) shown.textContent = code;
})();"""

LINK_CSS = """.link-page { max-width: 640px; margin: 0 auto; padding: 48px 20px 64px; }
.link-code { font: 700 1.6rem/1.3 ui-monospace, Menlo, monospace; letter-spacing: .04em; background: #fff; border: 2px solid var(--navy); border-radius: 12px; padding: 14px 18px; display: inline-block; }
.link-steps li { margin: 0 0 18px; }"""


def link_page():
    blocks = []
    for lang in LANGS:
        t, l = T[lang], LINK_T[lang]
        blocks.append(
            f'<div class="link-lang" data-lang="{lang}" lang="{t["html_lang"]}" hidden>\n'
            f'  <div class="link-j" hidden>\n    <h1>{l["j_h"]}</h1>\n    <p class="link-code" data-code></p>\n'
            f'    <ol class="link-steps"><li>{l["j_1"]}{stores(t)}</li><li>{l["j_2"]}</li></ol>\n'
            f'    <p class="lead">{l["j_has"]}</p>\n  </div>\n'
            f'  <div class="link-r" hidden>\n    <h1>{l["r_h"]}</h1>\n    <p class="lead">{l["r_p"]}</p>\n    {stores(t)}\n  </div>\n'
            f'  <p><a href="{page_file("index", lang)}">{l["home"]}</a></p>\n</div>')
    return ("<!DOCTYPE html>\n<html lang=\"nl\">\n<head>\n<meta charset=\"UTF-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n<base href=\"/\">\n"
            "<title>OCG — Open Cycling Group</title>\n<meta name=\"robots\" content=\"noindex\">\n"
            "<link rel=\"icon\" type=\"image/png\" href=\"favicon.png\">\n<link rel=\"apple-touch-icon\" href=\"ocg-icon.png\">\n"
            f"<link rel=\"stylesheet\" href=\"site.css?v={asset_version('site.css')}\">\n<style>\n{LINK_CSS}\n</style>\n</head>\n<body>\n"
            "<main class=\"link-page\">\n  <p><img src=\"brand/ocg-logo-horizontal.svg\" alt=\"OCG\" width=\"140\" height=\"42\"></p>\n"
            + "\n".join(blocks) + f"\n</main>\n<script>\n{LINK_SCRIPT}\n</script>\n</body>\n</html>\n")

if __name__ == "__main__":
    for lang in LANGS:
        pages = [("index", home), ("goodies", goodies), ("support", support), ("clubs", clubs), ("nieuw", nieuw), ("voorwaarden", voorwaarden)]
        if OPEN_ANY:
            pages.append(("account", account))
        pages += [(p["pagina"], product(p)) for p in PRODUCTS if not p.get("op_maat")]
        pages += [(p["pagina"], pakket(p)) for p in PAKKETTEN]
        for name, fn in pages:
            path = os.path.join(ROOT, page_file(name, lang))
            with open(path, "w", encoding="utf-8") as f:
                f.write(fn(lang))
            print("geschreven:", os.path.relpath(path, ROOT))
    path = os.path.join(ROOT, "link.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(link_page())
    print("geschreven:", os.path.relpath(path, ROOT))
    for lang in ("nl", "en"):
        path = os.path.join(ROOT, PRIVACY[lang])
        with open(path, "w", encoding="utf-8") as f:
            f.write(privacy(lang))
        print("geschreven:", os.path.relpath(path, ROOT))
