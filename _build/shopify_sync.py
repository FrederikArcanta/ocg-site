#!/usr/bin/env python3
"""Haalt producten, varianten en prijzen uit Shopify (Storefront API) en schrijft _build/shopify.json.

Gebruik:  python3 _build/shopify_sync.py && python3 _build/build.py   (vanuit de map ocg-site)

- Shopify is de bron voor prijzen en variant-id's (fase 3 van docs/webshop-plan.md). build.py leest enkel
  shopify.json en heeft zelf geen netwerk nodig; shopify.json staat in git, zodat elke build hetzelfde geeft.
- Het Storefront-token is publiek (alleen lezen en een cart aanmaken); het staat ook in de pagina's voor shop.js.
- Producthandle in Shopify = product-id op de site. Sjoepapkes komen volledig uit Shopify (catalog: titel, beschrijving,
  korte tekst = productveld custom.korte_tekst, opties, foto's, in nl/en/fr); pakketten houden hun teksten in products.json.
- Draait automatisch elke 10 minuten via .github/workflows/shopify-sync.yml (beslist 24/12): sync + build, en bij een
  wijziging een commit op main, dus meteen live. Met de hand kan ook: sync + build, daarna commit.
"""
import datetime
import json
import os
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = "ik50vk-n0.myshopify.com"
API = "2026-10"
TOKEN = "03fbca6ed0ad27887179c635e82f6b3c"

LANGS = ["nl", "en", "fr"]
MAX_W = 1100  # foto's via Shopify's eigen beeldtransformatie, nooit breder dan dit

QUERY = """query($after: String) @inContext(country: BE, language: %s) {
  products(first: 50, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes {
      handle title description productType tags
      kort: metafield(namespace: "custom", key: "korte_tekst") { value }
      options { name optionValues { name } }
      images(first: 20) { nodes { id url(transform: {maxWidth: %d}) altText width height } }
      variants(first: 100) { nodes { id availableForSale price { amount } selectedOptions { name value } image { id } } }
    }
  }
}"""

COLLECTIONS = """query @inContext(country: BE, language: %s) {
  collections(first: 50) { nodes { handle title products(first: 100) { nodes { handle } } } }
}"""


def gql(query, variables=None):
    req = urllib.request.Request(
        f"https://{STORE}/api/{API}/graphql.json",
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={"Content-Type": "application/json", "X-Shopify-Storefront-Access-Token": TOKEN})
    res = json.load(urllib.request.urlopen(req, timeout=30))
    if res.get("errors"):
        raise SystemExit(f"Shopify gaf een fout: {res['errors']}")
    return res["data"]


def _sid(gid):
    return gid.rsplit("/", 1)[-1] if gid else None


def fetch_products(lang):
    out, after = [], None
    while True:
        page = gql(QUERY % (lang.upper(), MAX_W), {"after": after})["products"]
        out += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return out
        after = page["pageInfo"]["endCursor"]


def fetch():
    """Varianten (NL-optiewaarden, zoals de site ze als sleutel gebruikt) + catalogus in drie talen + collecties."""
    per_lang = {lang: {p["handle"]: p for p in fetch_products(lang)} for lang in LANGS}
    nl = per_lang["nl"]
    variants, catalog = {}, {}
    for h, p in nl.items():
        variants[h] = [{
            "id": _sid(v["id"]),
            "cents": round(float(v["price"]["amount"]) * 100),
            "available": v["availableForSale"],
            "options": {o["name"]: o["value"] for o in v["selectedOptions"]},
            "image": _sid((v.get("image") or {}).get("id")),
        } for v in p["variants"]["nodes"]]
        tr = {lang: per_lang[lang].get(h, p) for lang in LANGS}

        def img(i, im):
            w, hgt = im["width"], im["height"]
            if w > MAX_W:
                w, hgt = MAX_W, round(hgt * MAX_W / w)
            return {"id": _sid(im["id"]), "url": im["url"], "w": w, "h": hgt,
                    "alt": {lang: (tr[lang]["images"]["nodes"][i]["altText"] or "") for lang in LANGS}}
        catalog[h] = {
            "title": {lang: tr[lang]["title"] for lang in LANGS},
            "description": {lang: tr[lang]["description"] for lang in LANGS},
            "kort": {lang: (tr[lang]["kort"] or {}).get("value", "") for lang in LANGS},
            "type": p["productType"], "tags": p["tags"],
            "options": [{"name": {lang: tr[lang]["options"][k]["name"] for lang in LANGS},
                         "values": [{lang: tr[lang]["options"][k]["optionValues"][j]["name"] for lang in LANGS}
                                    for j in range(len(o["optionValues"]))]}
                        for k, o in enumerate(p["options"])],
            "images": [img(i, im) for i, im in enumerate(p["images"]["nodes"])],
        }
    cols = {lang: gql(COLLECTIONS % lang.upper())["collections"]["nodes"] for lang in LANGS}
    collections = {c["handle"]: {
        "title": {lang: next(x["title"] for x in cols[lang] if x["handle"] == c["handle"]) for lang in LANGS},
        "products": [x["handle"] for x in c["products"]["nodes"]],
    } for c in cols["nl"]}
    return variants, catalog, collections


if __name__ == "__main__":
    variants, catalog, collections = fetch()
    data = {
        "_uitleg": "Gegenereerd door _build/shopify_sync.py; niet met de hand aanpassen.",
        "opgehaald": None,
        "storefront": {"url": f"https://{STORE}/api/{API}/graphql.json", "token": TOKEN},
        "products": variants,
        "catalog": catalog,
        "collections": collections,
    }
    path = os.path.join(ROOT, "_build", "shopify.json")
    # Enkel herschrijven als er in Shopify iets veranderd is: zo maakt de automatische sync geen lege commits.
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}
    if {k: v for k, v in old.items() if k != "opgehaald"} == {k: v for k, v in data.items() if k != "opgehaald"}:
        print("ongewijzigd: _build/shopify.json")
        raise SystemExit(0)
    data["opgehaald"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"geschreven: _build/shopify.json ({len(data['products'])} producten)")
