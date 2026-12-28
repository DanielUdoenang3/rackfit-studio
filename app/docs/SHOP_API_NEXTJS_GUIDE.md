# Shop API: Next.js Frontend Guide

Accounts, saved measurements, saved pieces, stock, cart, checkout with Paystack, orders, and the
community lookbook.

Products and photo try-on have their own guide: [`TRY_ON_API_NEXTJS_GUIDE.md`](TRY_ON_API_NEXTJS_GUIDE.md).
Read its **Setup** section first: this guide uses the same `/api/v1` rewrite and reply envelope.

---

## What changes on the site

| Today | With this API |
|---|---|
| Sign-in is a demo, "Continue as a guest" | Real accounts. **Guests can browse and use the avatar, but must sign in to buy, save, design or use photo try-on.** Remove the guest button |
| Saved pieces live in the browser | They live in the account. Send the browser's list once with `/me/saved/sync` |
| "RackFit never stores your measurements" | They are stored **only when the shopper presses save**, and can be deleted. **Change that sentence** on the account page, the fitting room and the privacy page |
| No "Add to bag" | Add it to the product page, studio and lookbook. Use `stock` to disable what is sold out |
| Prices in `$` | Prices are in naira (`currency: "NGN"`). Format with `price.currency` |
| `/design` only downloads a picture | Save, edit, and publish to the lookbook |

New pages needed: enter-the-code, forgot password, cart, checkout, **`/payment/verify`** (Paystack
returns here), orders, **`/orders/{id}`** (linked from emails), my designs, community lookbook.

---

## All endpoints

All under `/api/v1`. **Account** means signed in, otherwise `401` with `code: "SIGN_IN_REQUIRED"`.

| What | Endpoint | Who |
|---|---|---|
| Create an account | `POST /auth/register` | Anyone |
| Confirm the email | `POST /auth/verify-email` | Anyone |
| Send the code again | `POST /auth/resend-otp` | Anyone |
| Sign in / keep going / sign out | `POST /auth/login` · `/auth/refresh` · `/auth/logout` | Anyone |
| Forgotten password | `POST /auth/forgot-password` → `/auth/verify-reset-otp` → `/auth/reset-password` | Anyone |
| Change password | `POST /auth/change-password` | Account |
| My details | `GET` `PATCH /me` | Account |
| My measurements | `GET` `PUT` `DELETE /me/measurements` | Account |
| Saved pieces | `GET` `POST` `DELETE /me/saved`, `POST /me/saved/sync`, `DELETE /me/saved/{product}/{colour}` | Account |
| A brand and its size charts | `GET /brands/{id}` | Anyone |
| Cart | `GET` `DELETE /cart`, `POST /cart/items`, `PATCH` `DELETE /cart/items/{id}` | Account |
| Check out | `POST /orders` | Account |
| My orders | `GET /orders`, `GET /orders/{id}` | Account |
| Pay later / cancel | `POST /orders/{id}/pay` · `/orders/{id}/cancel` | Account |
| Did it go through? | `POST /payments/verify` | Account |
| My designs | `GET` `POST /designs`, `GET` `PATCH` `DELETE /designs/{id}`, `POST /designs/{id}/publish` · `/unpublish` | Account |
| Community lookbook | `GET /lookbook`, `GET /lookbook/{id}` | Anyone |
| Like / report | `PUT` `DELETE /lookbook/{id}/like`, `POST /lookbook/{id}/report` | Account |

---

## Signing in: nothing to store

Signing in sets two **HttpOnly cookies**. The browser sends them by itself, so do not put tokens in
`localStorage`. (The tokens are also in the reply, for mobile apps and tools. A website ignores them.)

| Cookie | Lasts | Production name |
|---|---|---|
| Access | 1 hour | `__Host-rackfit_access` |
| Refresh, only sent to `/auth` | 7 days | `__Secure-rackfit_refresh` |

When a request answers `401`, refresh once and repeat it. This wrapper does that. It uses the
`request` helper from the try-on guide's `lib/api.ts`:

```typescript
// lib/shop-api.ts
import { ApiError, request } from './api';

let refreshing: Promise<unknown> | null = null;

/** Like request(), but renews an expired session once. Every shop call goes through this. */
export async function shop<T>(path: string, init?: RequestInit): Promise<T> {
  try {
    return await request<T>(path, init);
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401 || path.startsWith('/auth/')) throw error;
    // Many requests can fail together: they share one refresh
    refreshing ??= request('/auth/refresh', { method: 'POST' }).finally(() => { refreshing = null; });
    await refreshing; // Throws when the session has really ended: send the shopper to /sign-in
    return request<T>(path, init);
  }
}

export const send = <T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) =>
  shop<T>(path, {
    method,
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });

/** The shop codes are not in the try-on FailureCode type, so read them as text. */
export const codeOf = (error: unknown): string | null =>
  error instanceof ApiError ? ((error.failure.data as { code?: string }).code ?? null) : null;
```

A `422` means a form field is wrong: `data.errors` is `[{ "field": "password", "message": "..." }]`.

---

## Accounts

### Create an account

`POST /auth/register` → `201`

```json
{ "name": "Ada Obi", "email": "ada@example.com", "password": "at least 8 characters" }
```

Then show the code page. A six-digit code is on its way by email. It lasts **10 minutes** and allows
**5 tries**; "Send again" works once a minute.

`POST /auth/verify-email` with `{ "email", "otp" }` → `200`, **and the shopper is signed in**:

```json
{
  "status": "success", "status_code": 200, "message": "Email confirmed. You are signed in.",
  "data": {
    "access_token": "...", "refresh_token": "...", "token_type": "bearer", "expires_in": 3600,
    "customer": {
      "id": "0193...", "name": "Ada Obi", "display_name": "Ada", "email": "ada@example.com",
      "phone": null, "email_verified": true, "default_address": null, "created_at": "2026-12-27T10:00:00+00:00"
    }
  }
}
```

### Sign in

`POST /auth/login` with `{ "email", "password" }` → the same reply.

| `code` | HTTP | What to do |
|---|---|---|
| `EMAIL_TAKEN` | 409 | Offer to sign in |
| `INVALID_CODE` | 400 | Wrong, expired, or five tries used. Offer "Send again" |
| `WRONG_CREDENTIALS` | 401 | Show the message. It never says which of the two was wrong |
| `EMAIL_NOT_VERIFIED` | 403 | Call `/auth/resend-otp`, then show the code page |
| `TOO_MANY_REQUESTS` | 429 | Wait `retry_after_seconds` |

### Forgotten password

1. `POST /auth/forgot-password` `{ email }`. Always `200`, whether or not the account exists.
2. `POST /auth/verify-reset-otp` `{ email, otp }` → `data.reset_token` (10 minutes, works once).
3. `POST /auth/reset-password` `{ reset_token, new_password }`. Every device is signed out. Go to sign-in.

`code: "RESET_EXPIRED"` at step 3 means start again.

### Plugging into the site's `AuthClient`

```typescript
// features/auth/api-client.ts
import { codeOf, send, shop } from '@/lib/shop-api';

export type Customer = {
  id: string; name: string; display_name: string; email: string; phone: string | null;
  email_verified: boolean; default_address: Address | null; created_at: string;
};
export type Address = { name: string; phone: string; street: string; city: string; state: string };

/** Who is signed in, or null. */
export const current = () => shop<Customer>('/me').catch(() => null);

export const signUp = (details: { name: string; email: string; password: string }) =>
  send<{ email: string }>('POST', '/auth/register', details);

export const confirmEmail = (email: string, otp: string) =>
  send<{ customer: Customer }>('POST', '/auth/verify-email', { email, otp });

/** 'needs-code' means the account exists but its email was never confirmed. */
export async function signIn(email: string, password: string): Promise<Customer | 'needs-code'> {
  try {
    return (await send<{ customer: Customer }>('POST', '/auth/login', { email, password })).customer;
  } catch (error) {
    if (codeOf(error) === 'EMAIL_NOT_VERIFIED') return 'needs-code';
    throw error;
  }
}

export const signOut = () => send('POST', '/auth/logout');
```

---

## My details

`PATCH /me` with any of `name`, `display_name`, `phone`, `default_address`.

- `display_name` is shown to everyone beside published designs. Without one, the first name is used.
- `phone` takes `0803 123 4567` or `+234...` and is stored as `+234...`.

### Saved measurements

The same values as the site's `AvatarProfile`. Lengths are **always centimetres**; `unit` is only how
to show them.

`PUT /me/measurements`

```json
{
  "preset": "woman", "volume": 62.5,
  "chest": 96, "waist": 78.5, "hip": 104, "shoulder": 41,
  "measured": ["chest", "waist"], "unit": "cm", "skin_tone": "tone-5"
}
```

Four more are optional: `height` and `inseam` in **cm** (100–230, 40–120), `foot_length` and `foot_width` in
**mm** (150–350, 60–140). One that is **not sent keeps its saved value**, so a page that does not know them
cannot wipe them. `null` clears it. In replies they are `null` when empty.

`measured` lists what was typed from a tape measure, and may name any of the eight. Keep it: only those may be called the shopper's
own size. `GET` returns `data.measurements`, or `null` when nothing is saved. On sign-in, load it into
the fitting room. The size chart is already in each product's `sizes[].garment`.

### Saved pieces

`POST /me/saved` with `{ "product_id", "colour_id", "size_id" }`. One entry per piece and colour, so
another size replaces it, just like the site's store does now. Every reply is the whole list.

Right after sign-in, bring in what the browser had saved, then clear the browser's copy:

```typescript
await send('POST', '/me/saved/sync', {
  items: localPieces.map((p) => ({ product_id: p.productId, colour_id: p.colorId, size_id: p.sizeId })),
});
```

---

## Stock

Every product now has `stock`: how many are left of each colour in each size.

```json
"stock": { "lilac": { "s": 0, "m": 5, "l": 2 }, "ink": { "s": 1, "m": 0, "l": 0 } }
```

`0` means sold out: show the size, but disable it. The site's `productSchema` drops keys it does not
know, so add it: `stock: z.record(z.string(), z.record(z.string(), z.number())).default({})`.

Products may also carry `tolerance`, `stretchPercent`, `toeShape`, `brand: { id, name }` and, on a shoe size,
`footWidthMm`. Each is left out when nobody has said.

Product replies may be up to a minute old in the browser. The cart and checkout always check the real number.

---

## Cart

`POST /cart/items` with `{ "product_id", "colour_id", "size_id", "quantity" }`. **Every cart reply is the whole cart**:

```json
{
  "items": [{
    "id": "0193...", "product_id": "halo-bomber", "product_name": "Halo Bomber",
    "colour_id": "lilac", "colour_label": "Lilac", "size_id": "m", "size_label": "M",
    "picture_url": null, "unit_price": 45000.0, "quantity": 2, "line_total": 90000.0,
    "in_stock": 5, "problem": null
  }],
  "count": 2, "currency": "NGN", "subtotal": 90000.0, "delivery_fee": 2500.0, "total": 92500.0,
  "can_check_out": true
}
```

- `picture_url` is `null` for the shop's own pieces: use the site's rendered still for `product_id` and `colour_id`.
- `problem` is `{ code, message }` when a line can no longer be bought: `SOLD_OUT`, `NOT_ENOUGH`,
  `UNAVAILABLE`, `NOT_PRICED`. Show the message on that line. It is not added up.
- Use `can_check_out` for the checkout button.

`POST /cart/items` and `PATCH /cart/items/{id}` refuse with `409` and a `code`: one of those above, plus
`in_stock`. Two more: `CART_FULL` (100 different pieces) and `TOO_MANY` (20 of one piece). A piece that does not exist answers
`404 PIECE_NOT_FOUND`. `POST` adds to the number, `PATCH` sets it. The cart has no request limit.

**"Add the whole look"** in the lookbook: call it once for each piece.

---

## Checkout

### 1. Place the order

`POST /orders` → `201`

```typescript
export type Payment = { reference: string; authorization_url: string; access_code: string };
export type OrderStatus = 'processing' | 'paid' | 'shipped' | 'delivered' | 'cancelled';
export type Order = {
  id: string; order_number: string; status: OrderStatus; is_paid: boolean;
  items: { product_id: string; product_name: string; colour_id: string; colour_label: string; size_id: string;
           size_label: string; picture_url: string | null; unit_price: number; quantity: number; line_total: number }[];
  currency: string; subtotal: number; delivery_fee: number; total: number;
  delivery_address: Address; customer_note: string | null;
  pay_before: string | null; cancel_reason: 'unpaid' | 'customer' | 'admin' | null;
  refunded: boolean; refund_amount: number | null;
  created_at: string; paid_at: string | null; shipped_at: string | null;
  delivered_at: string | null; cancelled_at: string | null; refunded_at: string | null;
};

export async function checkOut(address: Address, shownTotal: number, key: string) {
  const { order, payment } = await send<{ order: Order; payment: Payment | null }>('POST', '/orders', {
    address,
    expected_total: shownTotal,   // Refused if the price changed while they were typing
    idempotency_key: key,         // One crypto.randomUUID() per checkout page: a double click makes one order
  });
  if (payment) window.location.assign(payment.authorization_url);   // To Paystack
  else window.location.assign(`/orders/${order.id}`);               // Paystack was down: pay from the order
}
```

`state` must be one of Nigeria's 36 states or `FCT`. Delivery is one flat fee, already in the cart's `total`.

The order is now **`processing`**: placed, not paid. Its pieces are set aside until `pay_before` (one hour).
**No email is sent.**

| `code` | HTTP | What to do |
|---|---|---|
| `CART_EMPTY` | 409 | Back to the shop |
| `CART_CHANGED`, `SOLD_OUT` | 409 | Reload the cart and show its problems |
| `PRICE_CHANGED` | 409 | Show the new `total` and ask again |
| `CHECKOUT_CLOSED` | 503 | No delivery fee is set yet (admin settings) |
| `PAYMENTS_NOT_CONFIGURED` | 503 | No Paystack key on the server |

### 2. Paystack sends the shopper back

To `/payment/verify?trxref=...&reference=...`. **Never trust that address by itself**: ask the API.

```tsx
// app/payment/verify/page.tsx
'use client';
import { useEffect, useState } from 'react';
import { send } from '@/lib/shop-api';
import type { Order } from '@/lib/orders';

type Verified = { payment_status: 'success' | 'failed' | 'pending'; order: Order };

export default function VerifyPayment() {
  const [result, setResult] = useState<Verified | null>(null);

  useEffect(() => {
    const reference = new URLSearchParams(window.location.search).get('reference');
    if (!reference) return;
    let stopped = false;
    const ask = async (triesLeft: number) => {
      const next = await send<Verified>('POST', '/payments/verify', { reference }).catch(() => null);
      if (stopped) return;
      if (next) setResult(next);
      // A bank transfer can take a little while
      if ((!next || next.payment_status === 'pending') && triesLeft > 0) setTimeout(() => ask(triesLeft - 1), 4000);
    };
    void ask(10);
    return () => { stopped = true; };
  }, []);

  if (!result) return <p>Checking your payment…</p>;
  if (result.payment_status === 'success') return <p>Thank you! Order {result.order.order_number} is confirmed.</p>;
  return <a href={`/orders/${result.order.id}`}>We have not received your payment yet. See your order</a>;
}
```

If the shopper closes the page, Paystack also tells the server directly, so the order is still marked
paid and the confirmation email still goes out.

### 3. Order statuses

| `status` | Meaning | Show |
|---|---|---|
| `processing` | Placed, **not paid** | **Pay now** (`POST /orders/{id}/pay` → `payment.authorization_url`) and **Cancel** |
| `paid` | Paid, being prepared | Confirmation email sent |
| `shipped` | On its way | |
| `delivered` | Arrived | Delivered email sent |
| `cancelled` | `cancel_reason`: `unpaid` (time ran out), `customer`, or `admin` | If `refunded`, show `refund_amount` |

---

## Designs and the community lookbook

### Save a design

`POST /designs` as `multipart/form-data` → `201`

| Field | Required | What |
|---|---|---|
| `title` | Yes | Up to 80 characters |
| `description` | | Up to 500 |
| `colour_id` | | The tee's colour: `chalk`, `iris`, `ink` |
| `artwork` | | A JSON **file** with the Fabric.js state of each side, to edit it again. Up to 5 MB |
| `front`, `back` | One, to publish | The artwork alone: transparent PNG, from `toPng()` |
| `preview` | To publish | The finished tee from the front. Used on the lookbook card **and for photo try-on**, so show the whole tee on a plain background |
| `publish` | | `true` publishes at once. Otherwise it is a draft |

```typescript
type Side = 'front' | 'back';

export async function saveDesign(design: {
  title: string; colourId: string; publish: boolean;
  states: Record<Side, object | null>; prints: Partial<Record<Side, Blob>>; preview: Blob;
}) {
  const form = new FormData();
  form.append('title', design.title);
  form.append('colour_id', design.colourId);
  form.append('publish', String(design.publish));
  // A file, not a text field: designs holding pictures are too big for a text field
  form.append('artwork', new Blob([JSON.stringify(design.states)], { type: 'application/json' }), 'artwork.json');
  for (const side of ['front', 'back'] as const) {
    const print = design.prints[side];
    if (print) form.append(side, print, `${side}.png`);
  }
  form.append('preview', design.preview, 'preview.png');
  return shop<{ id: string; status: string }>('/designs', { method: 'POST', body: form });
}
```

Turn a data URL into a `Blob` with `await (await fetch(dataUrl)).blob()` (needs `data:` in the CSP's
`connect-src`), or use `canvas.toBlob`. Add `https://res.cloudinary.com` to `img-src`, and to
`connect-src` if textures are loaded with `fetch`. Load them with `crossOrigin = 'anonymous'` for WebGL.

`PATCH /designs/{id}` takes the same fields, only those that changed. `GET /designs/{id}` returns
`artwork` for the designer. `GET /designs` lists drafts and published ones, without `artwork`.

| `status` | Meaning |
|---|---|
| `draft` | Only the designer sees it |
| `published` | In the lookbook |
| `pending` | Waiting for an admin. Only if approval is turned on; today designs go live at once |
| `hidden` | Taken down. Show `hidden_reason`. It cannot be published again |

### The lookbook

`GET /lookbook?sort=newest|popular&page=1&page_size=24`, open to everyone:

```json
{
  "id": "0193...", "title": "Slow sun club", "description": null, "colour_id": "chalk",
  "front_url": "https://res.cloudinary.com/...", "back_url": null, "preview_url": "https://res.cloudinary.com/...",
  "variant_id": "design.0193...", "designer": "Ada", "likes": 12, "try_ons": 40, "liked": false,
  "published_at": "2026-12-27T10:00:00+00:00"
}
```

Show these beside the site's own outfits (Soft Landing and the rest), which stay in the frontend.

**Try it on:**
- **On the avatar** (no account needed): print `front_url` and `back_url` on the 3D tee in `colour_id`, as `/design` does.
- **On my photo**: send `variant_id` as it is to `POST /try-ons`.

Put a **Report** link on every design: `POST /lookbook/{id}/report` with
`{ "reason": "offensive" | "copied" | "spam" | "other", "note": "..." }`.

Buying a tee with someone's design is not offered yet.

---

## Scenarios

**1. A signed-out visitor presses "Add to bag".** `401 SIGN_IN_REQUIRED` → `/sign-in?next=/shop/halo-bomber`. After
sign-in, add it and return.

**2. Two people want the last one.** Both can have it in their cart. The first to check out gets it;
the second gets `409 SOLD_OUT`, and their cart stays as it was.

**3. The shopper leaves Paystack without paying.** The order stays `processing` for an hour with **Pay
now**. After that it is `cancelled` (`unpaid`) and the pieces go back on sale.

**4. The payment fails.** `payment_status: "failed"`. Show **Try again** → `POST /orders/{id}/pay`, which gives a new payment page.

**5. They pay just after the hour.** If the pieces are still there the order becomes `paid`. If not, it
stays `cancelled`, the message says we will be in touch, and an admin sees it flagged for a refund.

**6. The access cookie expires while shopping.** `shop()` refreshes it and repeats the request. The shopper notices nothing.

**7. They change their password on one phone.** Every other device gets `401` and must sign in again.

---

## Checklist

- [ ] The API's `PUBLIC_ORIGINS` has the shop's exact address. Otherwise every change answers `403 FORBIDDEN`.
- [ ] The API's `FRONTEND_URL` is the shop's address, and `/payment/verify` and `/orders/{id}` exist.
- [ ] The Paystack dashboard's webhook is `https://<shop>/api/v1/webhooks/paystack`.
- [ ] No token in `localStorage`; "Continue as a guest" removed.
- [ ] The "never stores measurements" sentences and the privacy page are updated.
- [ ] Prices use `price.currency`; sold-out sizes are disabled.
- [ ] The checkout button is disabled while the request runs, and sends an `idempotency_key`.
- [ ] CSP: `img-src` allows `https://res.cloudinary.com`.
- [ ] A Report link on every community design.
