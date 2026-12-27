# Photo Try-on & Products API: Next.js Frontend Guide

This guide explains how the shop frontend talks to the RackFit Python API: the product
catalogue, and photo try-on (a shopper's photo + a garment → an AI picture from Clothsy).

> **Accounts, cart, checkout, orders and the community lookbook** are in
> [`SHOP_API_NEXTJS_GUIDE.md`](SHOP_API_NEXTJS_GUIDE.md).
>
> **Photo try-on now needs a signed-in customer.** Browsing and the avatar stay open to everyone.

> **Changing over from the old TypeScript backend?** Read [Migrating from the old contract](#migrating-from-the-old-typescript-contract) first. Paths, field names and the reply envelope have changed.

---

## Overview

| What | Endpoint | Auth |
|---|---|---|
| List products (optionally by category) | `GET /api/v1/products?category=` | None |
| One product | `GET /api/v1/products/{id}` | None |
| Is photo try-on on? How many left? | `GET /api/v1/photo-status` | Anyone |
| Start a try-on | `POST /api/v1/try-ons` | Signed in |
| Ask how it is going | `GET /api/v1/try-ons/{id}` | Signed in |
| Load the finished picture | `GET /api/v1/try-ons/{id}/image` | Signed in |
| Remove my try-ons | `DELETE /api/v1/session-media` | Signed in |
| Uptime check | `GET /api/v1/health` | None |

The 3D rack, avatar, size comparison and fit advice run in the browser and do not call this API.

---

## How Photo Try-on Works

### The journey

1. The shopper picks a garment and colour, then takes or chooses a photo.
2. The browser shrinks the photo and strips its metadata (keep doing this; the server does it again).
3. The shopper ticks two boxes: *the person is an adult who agreed* and *I may use this photo*.
4. The browser sends the photo, the `variant_id`, the consent fields and a random
   `idempotency_key` to `POST /api/v1/try-ons`.
5. The server checks everything, cleans the photo, counts the try against the daily limit,
   uploads to Clothsy and **answers at once** with a job whose status is `pending`.
6. The browser asks `GET /api/v1/try-ons/{id}` **every 2.5 seconds** until the status is not `pending`.
7. When `ready`, the browser shows the picture from `data.image_url` (a link on our own site).
8. The shopper can remove the result at any time with `DELETE /api/v1/session-media`.

A background worker on the server also finishes jobs, so if the shopper closes the tab a
failed try is still given back to their daily limit.

### Architecture

```
Browser ──/api/v1/...──▶ Next.js (same address) ──rewrite──▶ Python API ──▶ Clothsy AI
                                                              │
                                                              ├── PostgreSQL (main database)
                                                              └── Redis (speed: limits, locks)
```

**The browser must always call its own address** (`/api/v1/try-ons`, not
`https://api.example.com/...`). Next.js forwards the request. This matters because:

- The sign-in cookie has no `Domain`. It only travels to the shop's own address.
- The site's security policy blocks connections to other addresses.
- Picture links come back without a domain (`/api/v1/try-ons/123/image`).
- You need no CORS settings at all.

### What the server promises

- **One key, one job.** Sending the same `idempotency_key` again (double-click, retry after a
  dropped connection) returns the same job and never spends a second try.
- **The photo is never stored.** It lives in memory for one request, is redrawn as a fresh
  JPEG (location and hidden data removed), and is sent to Clothsy. Nothing is written to disk,
  a database or a log.
- **A job belongs to one customer.** Anyone else asking for it gets `404`, exactly as if it never existed.
- **One photo, many pieces.** Send `previous_try_on_id` instead of the photo to try the next piece on the same photo.
- **Fair limits.** A failed try (Clothsy refused, or the job failed) is given back. A try the
  shopper cancelled mid-way is not, because Clothsy still charges for it.
- **Simulated is labelled.** In simulated mode `simulated` is `true` and the picture itself
  says "SIMULATED". Only a real Clothsy result reports mode `live`.

---

## Setup

### 1. Forward `/api/v1` to the Python API (`next.config.ts`)

Add the first line above the config object and the rest inside it:

```typescript
const apiOrigin = process.env['RACKFIT_API_ORIGIN'];

const config: NextConfig = {
  experimental: { proxyTimeout: 90_000 },
  async rewrites() {
    return {
      beforeFiles: apiOrigin
        ? [{ source: '/api/v1/:path*', destination: `${apiOrigin}/api/v1/:path*` }]
        : [],
      afterFiles: [],
      fallback: [],
    };
  },
  // ...everything that is already there stays
};
```

Then set `RACKFIT_API_ORIGIN`, e.g. `http://127.0.0.1:8000`.

Things that will surprise you:

- **The address is fixed when the site is built**, not when it starts. Set the variable
  before `npm run build`.
- **Keep `proxyTimeout: 90_000`.** Next.js gives up after 30 seconds by default, and starting a
  try-on (two uploads + a Clothsy call, with retries) can take longer. Without it a slow reply
  becomes a plain "Internal Server Error".
- Every proxy between the browser and the API must accept a body of about **4.3 MB** and wait
  at least **60 seconds**.

### 2. Security policy (CSP) and HTTPS

- **`img-src` must allow Cloudinary** if the shop shows a colour's `picture` (seller-added colours
  are stored there): add `https://res.cloudinary.com`. Try-on results need nothing extra, because
  they are served from the shop's own address.
- **`connect-src 'self'` is enough** for every API call, because the browser only ever calls its own address.
- **Production must be HTTPS.** The production sign-in cookies are `Secure`; on plain `http` the
  browser drops them and everything answers `401`. `localhost` in development is fine.

### 3. Base URL in code

Every call goes to the relative path `/api/v1/...` on the shop's own address. The helper in
[A small fetch helper](#a-small-fetch-helper) (`lib/api.ts`) defines it as `API = '/api/v1'`.

### 4. Running both locally

```bash
# Terminal 1: Python API
uvicorn app.main:app --port 8000

# Terminal 2: the frontend (PowerShell)
$env:RACKFIT_API_ORIGIN = "http://127.0.0.1:8000"
npm run dev
```

Open `http://localhost:3000/api/v1/health`. The reply's headers include `server: uvicorn`.

---

## The Reply Envelope

Every JSON reply has the same shape.

**Success**

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Try-on retrieved successfully.",
  "data": { "...": "..." }
}
```

**Failure**

```json
{
  "status": "failure",
  "status_code": 429,
  "message": "Too many try-ons at once. Wait a moment and try again.",
  "data": {
    "code": "RATE_LIMITED",
    "retryable": true,
    "retry_after_seconds": 24
  }
}
```

- `message` is written for shoppers. **Show it exactly as sent.**
- `data.code` is one of the 20 codes in the [error table](#error-codes). Use it for logic.
- `data.retryable: true` → show a "Try again" button.
- `data.retry_after_seconds` is only present sometimes. When present, the `Retry-After` header is set too.
- Every try-on, photo-status and session-media reply carries `Cache-Control: no-store`.
  Only product replies may be cached (see [List products](#1-list-products)).

### TypeScript types

```typescript
// lib/try-on-types.ts
export type ApiSuccess<T> = { status: 'success'; status_code: number; message: string; data: T };

export type FailureCode =
  | 'INVALID_REQUEST' | 'CONSENT_REQUIRED' | 'UNSUPPORTED_IMAGE' | 'IMAGE_TOO_LARGE'
  | 'IMAGE_TOO_SMALL' | 'PHOTO_REJECTED' | 'GARMENT_REJECTED' | 'PRODUCT_UNAVAILABLE'
  | 'SESSION_REQUIRED' | 'FORBIDDEN' | 'NOT_FOUND' | 'RATE_LIMITED' | 'QUOTA_REACHED'
  | 'PROVIDER_NOT_CONFIGURED' | 'PROVIDER_OUT_OF_CREDITS' | 'PROVIDER_UNAVAILABLE'
  | 'GENERATION_FAILED' | 'TIMED_OUT' | 'EXPIRED' | 'INTERNAL';

export type ApiFailure = {
  status: 'failure';
  status_code: number;
  message: string;
  // Try-on errors always carry `code` and `retryable`. Other errors (e.g. a product 404) send `data: {}`.
  data: { code?: FailureCode; retryable?: boolean; retry_after_seconds?: number };
};

export type TryOnStatus = 'pending' | 'ready' | 'failed' | 'expired';

export type TryOnJob = {
  id: string;
  status: TryOnStatus;
  variant_id: string;
  image_url: string | null;        // a link on this site when ready, otherwise null
  simulated: boolean;              // true → label the picture "Simulated"
  failure: { code: FailureCode; message: string; retryable: boolean } | null;
  created_at: string;              // ISO 8601 with time zone
  expires_at: string;              // 23 hours after created_at
};

export type PhotoStatus = { mode: 'live' | 'simulated' | 'off'; remaining: number; sign_in_required: boolean };

// Products: use the shop's own catalogue contract. The API serves exactly this shape.
export type { Product } from '@/domain/catalog/schema';
```

### A small fetch helper

```typescript
// lib/api.ts
import type { ApiFailure, ApiSuccess, FailureCode } from './try-on-types';

export const API = '/api/v1';

export class ApiError extends Error {
  constructor(public failure: ApiFailure) {
    super(failure.message);
  }
  get status() { return this.failure.status_code; }
  /** One of the 20 try-on codes, or null for other errors (e.g. a product 404). */
  get code(): FailureCode | null { return this.failure.data?.code ?? null; }
  get retryable() { return this.failure.data?.retryable ?? false; }
  get retryAfter() { return this.failure.data?.retry_after_seconds; }
}

const NETWORK: ApiFailure = {
  status: 'failure', status_code: 0,
  message: 'The try-on service did not answer. Try again in a moment.',
  data: { code: 'PROVIDER_UNAVAILABLE', retryable: true },
};

const UNEXPECTED: ApiFailure = {
  status: 'failure', status_code: 500,
  message: 'Something went wrong on our side. Try again in a moment.',
  data: { code: 'INTERNAL', retryable: true },
};

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API}${path}`, { credentials: 'same-origin', cache: 'no-store', ...init });
  } catch {
    throw new ApiError(NETWORK); // Offline, DNS, connection reset
  }
  const body = await response.json().catch(() => null);
  if (body?.status === 'success') return (body as ApiSuccess<T>).data;
  if (body?.status === 'failure') throw new ApiError(body as ApiFailure);
  // Not our JSON at all: a proxy error page, a gateway timeout, etc.
  throw new ApiError({ ...UNEXPECTED, status_code: response.status });
}
```

Always show `error.message` to the shopper; use `error.code` for decisions.

---

## Session Management

There is **nothing to manage in JavaScript**. Signing in sets HttpOnly cookies, `fetch` and `<img>`
send them by themselves, and photo try-on uses the same sign-in as the rest of the shop. See
[Signing in](SHOP_API_NEXTJS_GUIDE.md#signing-in-nothing-to-store).

- `401 SESSION_REQUIRED` means nobody is signed in, or the access cookie has expired. Call
  `POST /auth/refresh` once and repeat the request; if that fails too, go to the sign-in page.
  The `shop()` helper in that guide does this, so use it for try-on calls as well.
- Before starting a long try-on nothing needs refreshing: polling with `shop()` renews the cookie.

---

## API Endpoints

### 1. List products

**Endpoint:** `GET /api/v1/products`, no authentication.
**Filter:** `?category=tops|bottoms|shoes|accessories` (anything else answers `400`).

Products now live in the backend, where admins manage them. Each product in `data.products` has
**exactly the shape of the shop's own catalogue contract**, `productSchema` in
`src/domain/catalog/schema.ts`: same camelCase field names, same enums, same rules. Optional fields
(`compareSizeIds`, `footLengthMm`, a colour's `picture`, unset garment measurements) are **left
out**, never sent as `null`, because zod's `.optional()` refuses `null`. `stretch` is `null` when
the seller has not said, as the schema allows.

So the shop can keep every component as it is, and swap its static catalogue import for a fetch:

```typescript
// lib/catalog.ts
import { productSchema, type Product } from '@/domain/catalog/schema';
import { request } from './api';

export type Category = Product['category'];

/** All active products, validated with the shop's own schema. */
export async function getProducts(category?: Category): Promise<Product[]> {
  const query = category ? `?category=${category}` : '';
  const data = await request<{ products: unknown[]; total: number }>(`/products${query}`, { cache: 'default' });
  return data.products.map((p) => productSchema.parse(p));
}

export async function getProduct(id: string): Promise<Product> {
  return productSchema.parse(await request<unknown>(`/products/${id}`, { cache: 'default' }));
}

/** The id photo try-on expects for a colour: product id, a dot, colour id. */
export const variantId = (product: Product, colorId: string) => `${product.id}.${colorId}`;
```

**HTTP caching.** Product replies carry an `ETag` and
`Cache-Control: public, max-age=60, stale-while-revalidate=300`. Browsers reuse them for a minute,
then ask again with `If-None-Match`; if nothing changed the API answers **`304 Not Modified`** with
no body. `fetch` does this when called with `cache: 'default'`, as above. In a Server Component you
can use `fetch(url, { next: { revalidate: 60 } })`. On the server, products are cached for up to
5 minutes and every admin change clears them at once. Never cache try-on, photo-status or
session-media replies: they are personal and always `Cache-Control: no-store`.

**Response (200)**

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Products retrieved successfully.",
  "data": {
    "products": [
      {
        "id": "halo-bomber",
        "name": "Halo Bomber",
        "category": "tops",
        "summary": "Cropped satin bomber with a ribbed hem.",
        "material": "100% recycled nylon, polyester lining",
        "stretch": "none",
        "price": { "amount": 45000.0, "currency": "NGN", "placeholder": true },
        "hero": true,
        "fresh": false,
        "modes": ["rack", "avatar", "photo", "fit"],
        "colorways": [
          { "id": "lilac", "label": "Lilac", "hex": "#b9a3e3", "trimHex": "#2b2140", "available": true, "photo": true },
          { "id": "black", "label": "Black", "hex": "#111111", "trimHex": "#333333", "available": false, "photo": false }
        ],
        "sizes": [
          {
            "id": "m", "label": "M", "system": "alpha", "provenance": "sample-spec", "available": true,
            "garment": { "chest": 108.0, "waist": 100.0, "length": 62.0, "sleeve": 61.0, "shoulder": 46.0 }
          },
          {
            "id": "xxl", "label": "XXL", "system": "alpha", "provenance": "sample-spec", "available": true,
            "garment": { "chest": 132.0, "waist": 124.0, "length": 68.0, "sleeve": 64.0, "shoulder": 52.0 }
          }
        ],
        "defaultSizeId": "m",
        "compareSizeIds": ["m", "xxl"],
        "easeBands": {
          "chest": { "min": 8.0, "max": 14.0, "critical": true },
          "waist": { "min": 4.0, "max": 20.0, "critical": false }
        },
        "asset": { "kind": "top", "finish": "nylon", "version": 1, "coversFootCm": 0, "fittedSizeIds": ["m", "xxl"] },
        "rights": { "owner": "RackFit Studio", "license": "Original work" },
        "stock": { "lilac": { "m": 5, "xxl": 0 }, "black": { "m": 0, "xxl": 0 } }
      }
    ],
    "total": 1
  }
}
```

**`stock`** is how many are left of each colour in each size. `0` is sold out. The site's
`productSchema` ignores it until it is added there (see [Stock](SHOP_API_NEXTJS_GUIDE.md#stock)).

> **`src/domain/catalog/feed.ts` must be updated.** It still expects the earlier format
> (`description`, `price`, `colourways`, size labels). The API now sends full `productSchema`
> products with real measurements, so parse them directly and drop the merge.

**When to offer photo try-on for a colour:** `product.modes.includes('photo') && colorway.available && colorway.photo`.
`photo` is `true` exactly when the shop has uploaded a garment picture for that colour, so it is
always truthful. Shoes and accessories never have the `photo` mode.

**A colour's `picture`** is present only for a colour added by the seller (a Cloudinary URL). The
shop's own colours still use their rendered stills. If the shop shows `picture`, allow
`https://res.cloudinary.com` in the CSP's `img-src` (see Setup).

> **3D assets.** The GLB files for the rack and avatar still come from the frontend build. The
> product's `asset` (kind, finish, `version`, `fittedSizeIds`) tells the renderer which files to
> load. A product added in the admin appears in the 2D views at once, but needs its 3D files in
> the frontend build before it can appear on the 3D rack or the avatar.

### 2. One product

**Endpoint:** `GET /api/v1/products/{id}`, e.g. `/api/v1/products/halo-bomber`.
`data` is one product in the same shape. `404` if it does not exist or is hidden. Cached and
ETagged like the list.

### 3. Photo status

**Endpoint:** `GET /api/v1/photo-status`. **Always `200`**, even when signed out. Call it when
the try-on screen opens.

```typescript
import type { PhotoStatus } from './try-on-types';
export const getPhotoStatus = () => request<PhotoStatus>('/photo-status');
```

**Response (200)**

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Photo try-on status retrieved successfully.",
  "data": { "mode": "live", "remaining": 6, "sign_in_required": false }
}
```

| `mode` | Meaning | What the UI does |
|---|---|---|
| `live` | Clothsy is connected | Show the camera |
| `simulated` | Test pictures, no AI | Show the camera; label results "Simulated" |
| `off` | No Clothsy key | Hide the camera, point shoppers to the avatar |

`remaining` = how many try-ons this visitor may still start today (UTC). At `0`, disable the
button and show: *"You have used all the photo try-ons for today. The avatar still works."*

`sign_in_required` is `true` when nobody is signed in: show "Sign in to try it on your photo".

---

### Preparing the photo (before step 4)

The server accepts **JPEG or PNG only**, up to **4 MB**, at least **320 px** on the short side.
Phones often produce HEIC (iPhone) or huge JPEGs, so always redraw the photo in the browser
as a JPEG before sending. This also removes location data before it leaves the device.

```typescript
// lib/prepare-photo.ts
const MAX_EDGE = 1600;      // Plenty for try-on, keeps uploads around 300–600 KB
const MIN_EDGE = 320;

export async function preparePhoto(file: File): Promise<Blob> {
  // createImageBitmap applies the EXIF rotation, so the photo is upright
  const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' }).catch(() => null);
  if (!bitmap) throw new Error('That file could not be read as a photo. Use a JPEG or PNG.');
  if (Math.min(bitmap.width, bitmap.height) < MIN_EDGE) {
    throw new Error('That photo is too small to work with. Use one at least 320 pixels wide.');
  }
  const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  const ctx = canvas.getContext('2d')!;
  ctx.fillStyle = '#fff';               // Transparent PNGs get a white background
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  return new Promise((resolve, reject) =>
    canvas.toBlob(b => (b ? resolve(b) : reject(new Error('Could not prepare the photo.'))), 'image/jpeg', 0.88),
  );
}
```

**Taking a picture with the camera:** `<input type="file" accept="image/jpeg,image/png" capture="user">`
opens the camera on a phone. Without `capture` it offers the photo library, so give two buttons:
"Take a photo" and "Choose a photo". A laptop ignores `capture`; for a live camera there, draw a
`getUserMedia` video frame on a canvas and send it through `preparePhoto` as well.
 On iPhone, Safari hands
HEIC photos over as JPEG when `accept` lists only JPEG/PNG; `preparePhoto` covers the rest.
Some browsers (desktop Chrome/Firefox) cannot decode HEIC at all: the function then throws
the "could not be read" message, which is the right thing to show.

### 4. Start a try-on

**Endpoint:** `POST /api/v1/try-ons` with `multipart/form-data`.
**Success:** `202` with the job in `data`.

| Field | What it must be | If wrong |
|---|---|---|
| `photo` **or** `previous_try_on_id` | Exactly one of the two. `previous_try_on_id` is the `id` of one of the shopper's own try-ons from the last 23 hours | `INVALID_REQUEST`, `NOT_FOUND` |
| `photo` | JPEG or PNG file, up to 4 MB (4,194,304 bytes), at least 320 px on the short side | `UNSUPPORTED_IMAGE`, `IMAGE_TOO_LARGE`, `IMAGE_TOO_SMALL` |
| `variant_id` | Product, a dot, colour: `halo-bomber.lilac`. For a community design, its `variant_id`: `design.<id>` | `PRODUCT_UNAVAILABLE` |
| `idempotency_key` | 16 to 64 letters, digits, `_` or `-` | `INVALID_REQUEST` |
| `adult` | The text `true` | `CONSENT_REQUIRED` |
| `photo_rights` | The text `true` | `CONSENT_REQUIRED` |
| `consent_version` | The text `2026-12-15` | `CONSENT_REQUIRED` |

```typescript
import type { TryOnJob } from './try-on-types';

export const CONSENT_VERSION = '2026-12-15';

export function newIdempotencyKey() {
  return crypto.randomUUID().replace(/-/g, ''); // 32 hex characters
}

/** Send a photo the first time. After that, send the last job's id to dress the same photo again. */
export function startTryOn(args: { photo: Blob | { previousTryOnId: string }; variantId: string; idempotencyKey: string }) {
  const form = new FormData();
  if (args.photo instanceof Blob) form.append('photo', args.photo, 'photo.jpg');
  else form.append('previous_try_on_id', args.photo.previousTryOnId);
  form.append('variant_id', args.variantId);
  form.append('idempotency_key', args.idempotencyKey);
  form.append('adult', 'true');
  form.append('photo_rights', 'true');
  form.append('consent_version', CONSENT_VERSION);
  // Do NOT set Content-Type yourself: the browser adds the multipart boundary.
  return request<TryOnJob>('/try-ons', { method: 'POST', body: form });
}
```

**Trying many clothes on one photo.** Keep the `id` of the last job that worked. When the shopper picks
another piece, call `startTryOn({ photo: { previousTryOnId: id }, ... })` with a new key: no upload,
and no choosing the photo again. We never keep the photo; Clothsy holds it for 24 hours. If it is
gone the reply is `INVALID_REQUEST` ("Choose your photo again."), so ask for it again. Each piece
still counts as one try.

**Make one key per attempt, and reuse it for retries of that attempt.** Create the key when
the shopper presses "Try it on", keep it while you retry after a network error, and make a
new one only when they start a new attempt (new photo, new garment, or after a failure).

**Response (202)**

```json
{
  "status": "success",
  "status_code": 202,
  "message": "Try-on started.",
  "data": {
    "id": "1b0f6a4e-6c1c-4a35-9a0e-0d7b5f0c9a11",
    "status": "pending",
    "variant_id": "halo-bomber.lilac",
    "image_url": null,
    "simulated": false,
    "failure": null,
    "created_at": "2026-12-16T09:30:00.123456+00:00",
    "expires_at": "2026-12-17T08:30:00.123456+00:00"
  }
}
```

If the same key was already used, the reply is the same job with
`"message": "Try-on already started."`, and no second try is spent.

---

### 5. Ask how it is going

**Endpoint:** `GET /api/v1/try-ons/{id}`. **Success:** `200` with the job.

```typescript
export const getTryOn = (id: string) => request<TryOnJob>(`/try-ons/${id}`);
```

| `status` | Meaning | `image_url` | `failure` |
|---|---|---|---|
| `pending` | Still working. Ask again in 2.5 s | `null` | `null` |
| `ready` | Done | `/api/v1/try-ons/{id}/image` | `null` |
| `failed` | Did not work | `null` | `{ code, message, retryable }` |
| `expired` | Older than 23 hours | `null` | `null` |

> **A failed try-on is still a `200`.** The request worked; the answer is that the try-on did not.
> Read `data.failure`, not the HTTP status.

**Response (200), ready**

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Try-on retrieved successfully.",
  "data": {
    "id": "1b0f6a4e-6c1c-4a35-9a0e-0d7b5f0c9a11",
    "status": "ready",
    "variant_id": "halo-bomber.lilac",
    "image_url": "/api/v1/try-ons/1b0f6a4e-6c1c-4a35-9a0e-0d7b5f0c9a11/image",
    "simulated": false,
    "failure": null,
    "created_at": "2026-12-16T09:30:00.123456+00:00",
    "expires_at": "2026-12-17T08:30:00.123456+00:00"
  }
}
```

**Response (200), failed**

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Try-on retrieved successfully.",
  "data": {
    "id": "1b0f6a4e-6c1c-4a35-9a0e-0d7b5f0c9a11",
    "status": "failed",
    "variant_id": "halo-bomber.lilac",
    "image_url": null,
    "simulated": false,
    "failure": {
      "code": "GENERATION_FAILED",
      "message": "The try-on did not finish, and it did not count against your limit. Try again, or use a different photo.",
      "retryable": true
    },
    "created_at": "2026-12-16T09:30:00.123456+00:00",
    "expires_at": "2026-12-17T08:30:00.123456+00:00"
  }
}
```

The server stops waiting after **4 minutes** and reports `TIMED_OUT`. You do not need your
own timeout, but stop polling if the shopper leaves the screen.

---

### 6. Load the finished picture

**Endpoint:** `GET /api/v1/try-ons/{id}/image`. **Returns image bytes, not JSON.**

Just use the link in an `<img>`; the cookie goes with it automatically:

```tsx
{job.status === 'ready' && job.image_url && (
  <figure>
    <img src={job.image_url} alt="AI preview of you wearing the garment" />
    {job.simulated && <figcaption className="badge">Simulated</figcaption>}
  </figure>
)}
```

| Header | Value |
|---|---|
| `Content-Type` | `image/jpeg`, `image/png` or `image/webp` |
| `Cache-Control` | `private, no-store` |
| `Content-Disposition` | `inline; filename="rackfit-ai-preview"` |
| `X-Content-Type-Options` | `nosniff` |

Do not re-encode or re-save the picture (canvas, compression). Clothsy hides a "made with AI"
label inside the file, and re-saving removes it.

Errors on this route are JSON in the failure envelope: `SESSION_REQUIRED` (401),
`NOT_FOUND` (404, not ready or not yours), `EXPIRED` (410), `PROVIDER_UNAVAILABLE` (502).
If the `<img>` fails to load, call `getTryOn(id)` again to see why.

---

### 7. Remove my try-ons

**Endpoint:** `DELETE /api/v1/session-media`. **Success:** `200`. Deletes every try-on of the
signed-in customer. They stay signed in.

```typescript
export const clearSessionMedia = () =>
  request<{ cleared: number }>('/session-media', { method: 'DELETE' });
```

**Response (200)**

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Your try-ons were removed.",
  "data": { "cleared": 2 }
}
```

With none: `{"cleared": 0}`. After clearing, any open job link answers `404`;
remove the picture from the screen straight away.

> Clearing does **not** give back a try that was still running (Clothsy still charges for it).

---

### 8. Health

**Endpoint:** `GET /api/v1/health`. `200` with `{"ok": true, "photo_try_on": "live", "cache": "redis"}`,
or `503` with `{"ok": false}` in `data`. For uptime monitors, not for the UI.

---

## Putting It Together: a React hook

```typescript
// hooks/useTryOn.ts
'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, getTryOn, newIdempotencyKey, startTryOn } from '@/lib/api';
import { preparePhoto } from '@/lib/prepare-photo';
import type { TryOnJob } from '@/lib/try-on-types';

const POLL_MS = 2500;

export function useTryOn() {
  const [job, setJob] = useState<TryOnJob | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const keyRef = useRef<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const stop = () => clearTimeout(timer.current);
  useEffect(() => stop, []);

  const poll = useCallback((id: string) => {
    timer.current = setTimeout(async () => {
      try {
        const next = await getTryOn(id);
        setJob(next);
        if (next.status === 'pending') poll(id);
        else keyRef.current = null; // finished: the next attempt gets a new key
      } catch (e) {
        const err = e as ApiError;
        // A dropped connection while polling: keep asking
        if (err.retryable && err.code !== 'EXPIRED') poll(id);
        else { setError(err); keyRef.current = null; }
      }
    }, POLL_MS);
  }, []);

  const start = useCallback(async (file: File, variantId: string) => {
    stop();
    setError(null);
    setBusy(true);
    keyRef.current ??= newIdempotencyKey(); // reused if this is a retry of the same attempt
    try {
      const photo = await preparePhoto(file);
      const started = await startTryOn({ photo, variantId, idempotencyKey: keyRef.current });
      setJob(started);
      if (started.status === 'pending') poll(started.id);
    } catch (e) {
      if (!(e instanceof ApiError)) {
        // preparePhoto refused the file: nothing was sent, nothing was spent
        setError(new ApiError({ status: 'failure', status_code: 0, message: (e as Error).message,
          data: { code: 'UNSUPPORTED_IMAGE', retryable: false } }));
        keyRef.current = null;
        return;
      }
      setError(e);
      if (!e.retryable) keyRef.current = null;
    } finally {
      setBusy(false);
    }
  }, [poll]);

  const reset = useCallback(() => {
    stop();
    keyRef.current = null;
    setJob(null);
    setError(null);
  }, []);

  return { job, error, busy, start, reset };
}
```

---

## Scenarios

### Scenario 1: The happy path
1. Screen opens → `GET /photo-status` → `{"mode": "live", "remaining": 6, "sign_in_required": false}` → show the camera.
2. Shopper takes a photo, ticks both boxes, presses **Try it on** → key `a1b2...` created.
3. `POST /try-ons` → `202`, `status: "pending"`.
4. Poll every 2.5 s. ~30–45 s later → `status: "ready"`, `image_url` set.
5. Show `<img src={image_url}>`. `GET /photo-status` now says `remaining: 5`.

### Scenario 2: The shopper double-clicks
Two `POST /try-ons` leave with the **same** `idempotency_key`. Both get `202` with the **same
job id**. One try is spent, one Clothsy credit is used. Nothing to do on the frontend except
reuse the key.

### Scenario 3: The connection drops while starting
The `POST` was sent but the reply never arrived (`fetch` threw). Send it **again with the same
key**. If the server had already started the job, you get that job back; if not, it starts now.
Either way only one try is spent.

### Scenario 4: Clothsy rejects the photo
`POST /try-ons` → `422`:
```json
{ "status": "failure", "status_code": 422,
  "message": "The photo was not accepted. Use a clear, well-lit photo of one adult facing the camera.",
  "data": { "code": "PHOTO_REJECTED", "retryable": false } }
```
Show the message, let them pick another photo, make a **new** key. The try was given back.

### Scenario 5: The try-on fails at Clothsy
Polling returns `200` with `status: "failed"` and `failure.code: "GENERATION_FAILED"`,
`retryable: true`. Show `failure.message` and a **Try again** button (new key, same or new
photo). The try did not count.

### Scenario 6: Daily limit reached
`POST /try-ons` → `429` with `code: "QUOTA_REACHED"`, `retryable: false`. Disable the camera
button for today and show the message ("...The avatar still works."). Limits reset at
midnight UTC (1 AM in Lagos).

### Scenario 7: The site is busy
`POST /try-ons` → `429` with `code: "RATE_LIMITED"`, `retryable: true`, `retry_after_seconds: 24`.
Show the message and a countdown, then let them retry **with the same key**.

### Scenario 8: The shopper removes their result
Shopper presses **Remove my photo and result** → `DELETE /session-media` → `{"cleared": 1}`.
Remove the picture from the screen and reset the hook. A job that was still running keeps
counting against today's limit.

### Scenario 9: Coming back the next day
A job lasts 23 hours. An old one answers `status: "expired"`, and after clean-up `404`. Do not show old pictures; offer to run it again.

### Scenario 10: No Clothsy key on this deployment
`GET /photo-status` → `{"mode": "off", "remaining": 0, ...}`. Hide the camera, show "Compare sizes
on the avatar". If something still posts, it gets `503 PROVIDER_NOT_CONFIGURED`.

### Scenario 11: Credits ran out
`POST /try-ons` → `503 PROVIDER_OUT_OF_CREDITS`, `retryable: false`. Hide the camera for
this visit and point to the avatar. (Admins see the credit balance in the dashboard.)

### Scenario 12: A request from somewhere else
A `POST`/`DELETE` without the shop's own `Origin` header gets `403 FORBIDDEN`. Browsers always
send `Origin` on these, so you only see this if the site's address is missing from the
server's `PUBLIC_ORIGINS`. Tell the backend team.

---

## Error Codes

Show `message` exactly as sent. The ones marked **Retry** should show a "Try again" button.

| Code | HTTP | Retry | Message |
|---|---|---|---|
| `INVALID_REQUEST` | 400 | No | That request was incomplete. Choose your photo again. |
| `CONSENT_REQUIRED` | 403 | No | Confirm you are an adult and have the right to use this photo before sending it. |
| `UNSUPPORTED_IMAGE` | 415 | No | That file could not be read as a photo. Use a JPEG or PNG. |
| `IMAGE_TOO_LARGE` | 413 | No | That photo is over 4 MB. Choose a smaller one. |
| `IMAGE_TOO_SMALL` | 422 | No | That photo is too small to work with. Use one at least 320 pixels wide. |
| `PHOTO_REJECTED` | 422 | No | The photo was not accepted. Use a clear, well-lit photo of one adult facing the camera. |
| `GARMENT_REJECTED` | 422 | No | This garment image was not accepted. Try another piece. |
| `PRODUCT_UNAVAILABLE` | 422 | No | Photo try-on is not offered for this piece. |
| `SESSION_REQUIRED` | 401 | No | Sign in to try pieces on your photo. |
| `FORBIDDEN` | 403 | No | That request came from somewhere else and was blocked. |
| `NOT_FOUND` | 404 | No | That try-on is no longer here. |
| `RATE_LIMITED` | 429 | **Yes** | Too many try-ons at once. Wait a moment and try again. |
| `QUOTA_REACHED` | 429 | No | You have used all the photo try-ons for today. The avatar still works. |
| `PROVIDER_NOT_CONFIGURED` | 503 | No | Photo try-on is not connected on this site yet. Use the avatar to compare sizes. |
| `PROVIDER_OUT_OF_CREDITS` | 503 | No | Photo try-on has run out of credits. Use the avatar to compare sizes. |
| `PROVIDER_UNAVAILABLE` | 502 | **Yes** | The try-on service did not answer. Try again in a moment. |
| `GENERATION_FAILED` | 502 | **Yes** | The try-on did not finish, and it did not count against your limit. Try again, or use a different photo. |
| `TIMED_OUT` | 504 | **Yes** | The try-on took too long, so we stopped waiting. Try again, or compare sizes on the avatar. |
| `EXPIRED` | 410 | **Yes** | This result has expired. Run it again to see it. |
| `INTERNAL` | 500 | **Yes** | Something went wrong on our side. Try again in a moment. |

`GENERATION_FAILED`, `TIMED_OUT` and `PHOTO_REJECTED` can also arrive inside a `200` job's
`failure` object while polling.

---

## Checklist Before Going Live

- [ ] `next.config.ts` rewrite in place, `proxyTimeout: 90_000`, `RACKFIT_API_ORIGIN` set **before** `npm run build`.
- [ ] The shop's public address is in the API's `PUBLIC_ORIGINS` (ask the backend team).
- [ ] Site served over HTTPS; CSP `img-src` allows `https://res.cloudinary.com` if garment pictures are shown.
- [ ] Every upstream proxy accepts ~4.3 MB bodies and waits ≥ 60 s.
- [ ] Photos go through `preparePhoto` (JPEG, ≤ 1600 px) before sending.
- [ ] One idempotency key per attempt, reused on retries of that attempt.
- [ ] Polling every 2.5 s, stopped when the shopper leaves the screen.
- [ ] `message` shown exactly as sent; "Try again" only when `retryable` is `true`.
- [ ] A failed try-on is read from `data.failure` on a `200`, not from the HTTP status.
- [ ] Results labelled "Simulated" when `simulated` is `true`; pictures never re-encoded.
- [ ] Camera hidden when `photo-status` says `off`, disabled when `remaining` is `0`.
- [ ] "Remove my photo and result" button calls `DELETE /session-media` and clears the screen.
- [ ] Browser tests pass against the API in simulated mode (see below).

---

## Migrating from the Old TypeScript Contract

The Python API keeps every behaviour of the old backend but changes the wire format to match
our other APIs. `src/domain/try-on/contract.ts` and the fetch code need these updates:

| Old | New |
|---|---|
| `/api/try-ons`, `/api/photo-status`, ... | `/api/v1/try-ons`, `/api/v1/photo-status`, ... |
| Bare body: `{ id, status, ... }` | Wrapped: `{ status: "success", status_code, message, data: { id, status, ... } }` |
| Error: `{ error: { code, message, retryable, retryAfterSeconds } }` | `{ status: "failure", status_code, message, data: { code, retryable, retry_after_seconds } }` |
| Form fields `variantId`, `idempotencyKey`, `photoRights`, `consentVersion` | `variant_id`, `idempotency_key`, `photo_rights`, `consent_version` |
| Job fields `variantId`, `imageUrl`, `createdAt`, `expiresAt` | `variant_id`, `image_url`, `created_at`, `expires_at` |
| `{"cleared": 2}` | `data: {"cleared": 2}` |
| `{"mode": "live", "remaining": 6}` | `data: {"mode": "live", "remaining": 6, "sign_in_required": false}` |
| Anyone can start a try-on | Only a signed-in customer. The `rackfit` session cookie is gone |
| `{"ok": true, "photoTryOn": "live"}` | `data: {"ok": true, "photo_try_on": "live", "cache": "redis"}` |
| Products built into the site (`src/content`) | `GET /api/v1/products`, managed by admins. Same `productSchema` shape: parse with it and keep every component unchanged |

Note the two `status` fields: the envelope's `status` is `"success"`/`"failure"`; the job's
`data.status` is `pending`/`ready`/`failed`/`expired`.

After updating, run the browser tests with the server in simulated mode:

```bash
# API (.env or environment)
ENVIRONMENT=production
PUBLIC_ORIGINS=http://localhost:3210
PHOTO_PROVIDER=simulated
TRYON_SESSION_DAILY_LIMIT=3
TRYON_CLIENT_DAILY_LIMIT=500
TRYON_GLOBAL_DAILY_LIMIT=500
TRYON_GLOBAL_MINUTE_LIMIT=500

# Frontend
npx playwright install chromium
$env:RACKFIT_API_ORIGIN = "http://127.0.0.1:8000"
npm run test:e2e
```

The old test that checks the anonymous cookie (`__Host-rackfit`) no longer applies: remove it, and
sign the test browser in first.
