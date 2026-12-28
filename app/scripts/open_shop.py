"""Does what an admin does by hand: adds the pieces, prices them, fills the
shelves and sets the delivery fee. It needs nothing but Python 3.10 or newer.

    python open_shop.py catalogue.json --email you@example.com \
        --stock 10 --delivery-fee 2500 --use-catalogue-prices

It is safe to run again. A piece that is there is not sent again, a real price
is not changed, and a piece that has any stock keeps its numbers.
"""
import argparse
import getpass
import http.client
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

LIVE = "https://api-rackfit-studio.onrender.com"
TRIES = 6

# New Pythons open a secure connection with a message too big for one network
# packet, and some networks drop the second one ("The handshake operation timed
# out"). A single ordinary key type keeps it in one packet, and is just as checked.
TLS = ssl.create_default_context()
TLS.set_ecdh_curve("prime256v1")


class Shop:
    def __init__(self, origin: str):
        self.base = origin.rstrip("/") + "/api/v1/admin"
        self.token = None

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path, data=data, headers=headers, method=method)
        # Every call here can be sent twice without harm, so a bad connection is
        # tried again. A 502, 503 or 504 is Render waking up or restarting.
        for attempt in range(1, TRIES + 1):
            try:
                with urllib.request.urlopen(request, timeout=90, context=TLS) as reply:
                    return json.load(reply)["data"]
            except urllib.error.HTTPError as error:
                text = error.read().decode(errors="replace")
                if error.code not in (502, 503, 504) or attempt == TRIES:
                    raise SystemExit(f"{method} {path} answered {error.code}: {text}")
                reason = f"the server answered {error.code}"
            except (OSError, http.client.HTTPException, ValueError) as error:
                reason = str(getattr(error, "reason", error)) or type(error).__name__
                if attempt == TRIES:
                    raise SystemExit(
                        f"Could not reach {self.base}: {reason}\n"
                        "Check your internet or try another network, then run the same "
                        "command again. It carries on from where it stopped.")
            wait = 3 * attempt
            print(f"Connection problem ({reason}). Trying again in {wait} seconds...", flush=True)
            time.sleep(wait)

    def products(self) -> dict[str, dict]:
        found, page, pages = {}, 1, 1
        while page <= pages:
            data = self.call("GET", f"/products?page={page}&page_size=100")
            found.update({p["id"]: p for p in data["products"]})
            pages, page = data["pagination"]["total_pages"], page + 1
        return found


def main() -> None:
    ask = argparse.ArgumentParser()
    ask.add_argument("catalogue")
    ask.add_argument("--email", required=True)
    ask.add_argument("--stock", type=int, required=True,
                     help="how many of every colour in every size")
    ask.add_argument("--delivery-fee", type=float, required=True,
                     help="in naira, 0 for free delivery")
    ask.add_argument("--use-catalogue-prices", action="store_true",
                     help="sell at the prices written in catalogue.json")
    ask.add_argument("--api", default=LIVE)
    args = ask.parse_args()

    with open(args.catalogue, encoding="utf-8") as file:
        catalogue = json.load(file)["products"]
    shop = Shop(args.api)
    login = {"email": args.email, "password": getpass.getpass("Admin password: ")}
    shop.token = shop.call("POST", "/auth/login", login)["access_token"]

    # 1. The pieces. The API writes over what it is sent, so send only new ones.
    known = shop.products()
    missing = [p for p in catalogue if p["id"] not in known]
    if missing:
        made = shop.call("POST", "/products/import", {"products": missing})
        print("Added", len(made["created"]), "pieces")
        known = shop.products()

    unpriced = []
    for piece in catalogue:
        name = urllib.parse.quote(piece["id"])

        # 2. The price, before the stock, so nothing sells at a sample price.
        price = known[piece["id"]]["price"]
        if price["placeholder"] or price["currency"] != "NGN":
            if not args.use_catalogue_prices:
                unpriced.append(piece["id"])
                continue
            real = {"amount": piece["price"]["amount"], "currency": "NGN",
                    "placeholder": False}
            shop.call("PATCH", f"/products/{name}", {"price": real})

        # 3. The stock, but only where nobody has counted anything yet.
        stock = shop.call("GET", f"/products/{name}/stock")["stock"]
        if any(left for sizes in stock.values() for left in sizes.values()):
            continue
        items = [{"colour_id": c["id"], "size_id": s["id"], "quantity": args.stock}
                 for c in piece["colorways"] for s in piece["sizes"]]
        shop.call("PUT", f"/products/{name}/stock", {"items": items})
        print("Ready to sell:", piece["name"])

    # 4. The delivery fee, unless there is one.
    if shop.call("GET", "/settings")["delivery_fee"] is None:
        shop.call("PATCH", "/settings", {"delivery_fee": args.delivery_fee})
        print("Checkout is open")
    if unpriced:
        print("Still without a price, so left without stock:", ", ".join(unpriced))


if __name__ == "__main__":
    main()
