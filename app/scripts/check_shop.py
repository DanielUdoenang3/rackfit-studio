"""Says what still keeps the shop from selling. It only reads, and needs no login.

    python check_shop.py catalogue.json
"""
import json
import sys
import urllib.request

API = sys.argv[2] if len(sys.argv) > 2 else "https://api-rackfit-studio.onrender.com"

with open(sys.argv[1], encoding="utf-8") as file:
    wanted = {p["id"]: p for p in json.load(file)["products"]}
with urllib.request.urlopen(f"{API}/api/v1/products", timeout=90) as reply:
    listed = {p["id"]: p for p in json.load(reply)["data"]["products"]}


def colours(piece: dict) -> set[str]:
    return {c["id"] for c in piece["colorways"]}


here = {i: p for i, p in listed.items() if i in wanted}
missing = sorted(wanted.keys() - here.keys())
lacking = [i for i, p in here.items() if colours(wanted[i]) - colours(p)]
sample = [i for i, p in here.items()
          if p["price"]["placeholder"] or p["price"]["currency"] != "NGN"]
empty = [i for i, p in here.items()
         if not any(n for sizes in p.get("stock", {}).values() for n in sizes.values())]

print(f"{len(here)} of {len(wanted)} pieces are in the database")
for problem, names in (("missing", missing), ("without all colours", lacking),
                       ("at a sample price", sample), ("without any stock", empty)):
    if names:
        print(f"{len(names)} {problem}: {', '.join(names)}")
if not (missing or lacking or sample or empty):
    print("Everything can be sold. Check the delivery fee in Settings.")
