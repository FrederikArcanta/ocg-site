#!/usr/bin/env python3
"""Haalt producten, varianten en prijzen uit Shopify (Storefront API) en schrijft _build/shopify.json.

Gebruik:  python3 _build/shopify_sync.py && python3 _build/build.py   (vanuit de map ocg-site)

- Shopify is de bron voor prijzen en variant-id's (fase 3 van docs/webshop-plan.md). build.py leest enkel
  shopify.json en heeft zelf geen netwerk nodig; shopify.json staat in git, zodat elke build hetzelfde geeft.
- Het Storefront-token is publiek (alleen lezen en een cart aanmaken); het staat ook in de pagina's voor shop.js.
- Producthandle in Shopify = product-id in products.json (koerstruitje, smileys, emoji, ambassadeur, seats, club, team).
"""
import datetime
import json
import os
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = "ik50vk-n0.myshopify.com"
API = "2026-10"
TOKEN = "03fbca6ed0ad27887179c635e82f6b3c"

QUERY = """query($after: String) @inContext(country: BE, language: NL) {
  products(first: 50, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes {
      handle
      variants(first: 100) { nodes { id availableForSale price { amount } selectedOptions { name value } } }
    }
  }
}"""


def fetch():
    out, after = {}, None
    while True:
        req = urllib.request.Request(
            f"https://{STORE}/api/{API}/graphql.json",
            data=json.dumps({"query": QUERY, "variables": {"after": after}}).encode(),
            headers={"Content-Type": "application/json", "X-Shopify-Storefront-Access-Token": TOKEN})
        res = json.load(urllib.request.urlopen(req, timeout=30))
        if res.get("errors"):
            raise SystemExit(f"Shopify gaf een fout: {res['errors']}")
        page = res["data"]["products"]
        for p in page["nodes"]:
            out[p["handle"]] = [{
                "id": v["id"].rsplit("/", 1)[-1],
                "cents": round(float(v["price"]["amount"]) * 100),
                "available": v["availableForSale"],
                "options": {o["name"]: o["value"] for o in v["selectedOptions"]},
            } for v in p["variants"]["nodes"]]
        if not page["pageInfo"]["hasNextPage"]:
            return out
        after = page["pageInfo"]["endCursor"]


if __name__ == "__main__":
    data = {
        "_uitleg": "Gegenereerd door _build/shopify_sync.py; niet met de hand aanpassen.",
        "opgehaald": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "storefront": {"url": f"https://{STORE}/api/{API}/graphql.json", "token": TOKEN},
        "products": fetch(),
    }
    path = os.path.join(ROOT, "_build", "shopify.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"geschreven: _build/shopify.json ({len(data['products'])} producten)")
