# Admin Dashboard API Guide

This guide explains how the RackFit admin dashboard talks to the API: signing in, managing
products, colourways and garment pictures, and watching photo try-ons and Clothsy credits.

---

## Overview

| Area | What admins can do |
|---|---|
| **Auth** | Sign in, refresh the token, view and edit their profile, change password |
| **Admins** (super admin only) | List, create, activate and deactivate admins |
| **Products** | Create, list, search, edit, hide and delete products |
| **Colourways** | Add, edit, hide and delete the colours of a product |
| **Garment pictures** | Upload the picture Clothsy dresses shoppers in (stored on Cloudinary) |
| **Try-ons** | List every photo try-on; daily statistics; credits used; speed |
| **Clothsy** | See how many credits are left |

### How products relate to photo try-on

```
Product  "halo-bomber"  (modes: rack, avatar, photo)
 ├── Colourway "lilac"  → variant_id "halo-bomber.lilac"  → garment picture on Cloudinary ✅ photo try-on offered
 └── Colourway "sand"   → variant_id "halo-bomber.sand"   → no picture yet              ❌ not offered
```

Photo try-on is offered for a colourway only when **all** of these are true:

1. The product is active (`is_active: true`).
2. The product's `modes` includes `"photo"`. Leave it out for shoes and hats; Clothsy only
   documents garments.
3. The colourway is available (`available: true`).
4. The colourway has a garment picture.

The shop reads products from `GET /api/v1/products`. Every admin change clears the shop's
product caches (the list, the product, and its try-on lookup), so changes show up at once on
the server. Browsers may keep a copy for up to a minute (HTTP caching).

---

## Base URL

```
https://<api-host>/api/v1/admin
```

Unlike the shop, the admin dashboard calls the API **directly** (no Next.js rewrite needed).
Add the dashboard's address to the server's `CORS_ORIGINS`.

## Authentication

Every admin endpoint except `login` and `refresh` needs the access token:

```typescript
const headers = { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json' };
```

| Token | Lifetime (default) | Use |
|---|---|---|
| `access_token` | 1 hour (`expires_in` seconds) | `Authorization: Bearer ...` on every call |
| `refresh_token` | 7 days | `POST /auth/refresh` to get a new pair |

When any call answers `401`, refresh once and retry; if refresh also fails, send the admin to
the login page.

### Creating the first admin

The very first super admin is created on the server, not through the API:

```bash
python -m app.scripts.create_admin --email you@rackfit.com --first-name Annabel --last-name Eteng --super
```

After that, super admins create other admins from the dashboard.

### Trying calls in the browser (Swagger)

Open `https://<api-host>/docs`, click **Authorize**, enter your **email in the "username" box**
and your password, leave client id/secret empty, and click Authorize. Every admin call on that
page then sends your token. (The button uses a separate form-based endpoint; the dashboard
itself uses `POST /auth/login` with JSON as shown below.)

## The Reply Envelope

Same as every RackFit API:

```json
{ "status": "success", "status_code": 200, "message": "Products retrieved successfully.", "data": { } }
```

```json
{ "status": "failure", "status_code": 404, "message": "Product not found.", "data": {} }
```

Validation errors (`422`) list the fields:

```json
{
  "status": "failure",
  "status_code": 422,
  "message": "Validation error.",
  "data": {
    "errors": [
      { "field": "id", "message": "Value error, Use lowercase letters, digits and single dashes, e.g. halo-bomber (max 64)." },
      { "field": "modes", "message": "Value error, Unknown mode 'tv'. Allowed: rack, avatar, photo." }
    ]
  }
}
```

### A small client

```typescript
// lib/admin-api.ts
const BASE = `${process.env.NEXT_PUBLIC_API_URL}/api/v1/admin`;

export class AdminApiError extends Error {
  constructor(public status: number, message: string, public data: any) { super(message); }
}

let accessToken = typeof window !== 'undefined' ? localStorage.getItem('admin_access_token') : null;
let refreshToken = typeof window !== 'undefined' ? localStorage.getItem('admin_refresh_token') : null;

function saveTokens(data: { access_token: string; refresh_token: string }) {
  accessToken = data.access_token;
  refreshToken = data.refresh_token;
  localStorage.setItem('admin_access_token', accessToken);
  localStorage.setItem('admin_refresh_token', refreshToken);
}

async function refresh(): Promise<boolean> {
  if (!refreshToken) return false;
  const res = await fetch(`${BASE}/auth/refresh`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
  if (!res.ok) return false;
  saveTokens((await res.json()).data);
  return true;
}

export async function adminRequest<T>(path: string, init: RequestInit = {}, retried = false): Promise<T> {
  const isForm = init.body instanceof FormData;
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      ...(isForm ? {} : { 'Content-Type': 'application/json' }),
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
      ...init.headers,
    },
  });
  if (res.status === 401 && !retried && (await refresh())) return adminRequest<T>(path, init, true);
  const body = await res.json();
  if (body.status !== 'success') throw new AdminApiError(res.status, body.message, body.data);
  return body.data as T;
}

export { saveTokens };
```

---

## Auth Endpoints

### 1. Login

**Endpoint:** `POST /auth/login`

```typescript
const data = await adminRequest<LoginData>('/auth/login', {
  method: 'POST',
  body: JSON.stringify({ email: 'annabel@rackfit.com', password: '••••••••••' }),
});
saveTokens(data);
```

**Response (200)**

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Login successful.",
  "data": {
    "access_token": "eyJhbGciOi...",
    "refresh_token": "eyJhbGciOi...",
    "token_type": "bearer",
    "expires_in": 3600,
    "admin": {
      "id": "0193f1d2-7c4e-7a10-9b2f-5d8e1c0a4b77",
      "email": "annabel@rackfit.com",
      "first_name": "Annabel",
      "last_name": "Eteng",
      "is_super_admin": true,
      "is_active": true,
      "last_login": "2026-12-22T06:30:00.000000+00:00",
      "created_at": "2026-12-20T10:00:00.000000+00:00",
      "updated_at": "2026-12-22T06:30:00.000000+00:00"
    }
  }
}
```

**Errors:** `401` "Invalid email or password." (same for an unknown email and a wrong
password), `403` account deactivated.

### 2. Refresh the token

**Endpoint:** `POST /auth/refresh`. Body `{ "refresh_token": "..." }`. Returns a new
`access_token` and `refresh_token` (same shape as login, without `admin`).

### 3. Profile

- `GET /auth/profile`: the signed-in admin (the `admin` object above).
- `PATCH /auth/profile`: body `{ "first_name"?: string, "last_name"?: string }`.

### 4. Change password

**Endpoint:** `POST /auth/change-password`

```json
{ "current_password": "old-password", "new_password": "a-new-strong-password", "confirm_new_password": "a-new-strong-password" }
```

New password: 10 to 72 characters. `400` if the current password is wrong or the two new ones differ.

### 5. Manage admins (super admin only)

| Endpoint | Body | Result |
|---|---|---|
| `GET /auth/admins` | none | `data.admins[]`, `data.total` |
| `POST /auth/admins` | `{ first_name, last_name, email, password, is_super_admin? }` | `201` + the new admin |
| `POST /auth/admins/{id}/activate` | none | the admin |
| `POST /auth/admins/{id}/deactivate` | none | the admin. Their tokens stop working at once |

A normal admin calling these gets `403`. An admin cannot deactivate themselves. A duplicate
email gets `409`.

---

## Product Endpoints

In every path, `{product_id}` can be the product's `id` (slug, e.g. `halo-bomber`) or its
`uuid`, and `{colourway_id}` can be the colour's `id` (e.g. `lilac`) or its `uuid`.

### The admin product object

```json
{
  "id": "halo-bomber",
  "uuid": "0193f1d2-8a01-7c22-b1e3-2f9a6d4c8e10",
  "name": "Halo Bomber",
  "description": "Cropped satin bomber.",
  "category": "outerwear",
  "price": 45000.0,
  "currency": "NGN",
  "sizes": ["S", "M", "L"],
  "modes": ["rack", "avatar", "photo"],
  "photo_try_on": true,
  "is_active": true,
  "sort_order": 0,
  "created_at": "2026-12-22T06:40:00.000000+00:00",
  "updated_at": "2026-12-22T06:41:00.000000+00:00",
  "colourways": [
    {
      "id": "lilac",
      "uuid": "0193f1d2-8a02-7d33-a4c1-7e2b9f0d1a22",
      "variant_id": "halo-bomber.lilac",
      "label": "Lilac",
      "hex_code": "#B9A3E3",
      "available": true,
      "garment_image_url": "https://res.cloudinary.com/<cloud>/image/upload/v1734/rackfit/garments/halo-bomber.lilac.png",
      "sort_order": 0,
      "created_at": "2026-12-22T06:40:00.000000+00:00",
      "updated_at": "2026-12-22T06:41:00.000000+00:00"
    }
  ]
}
```

| Field | Rules |
|---|---|
| `id` | Lowercase letters, digits, single dashes. Max 64. Unique. This is the public id |
| `name` | 1–120 characters (sent to Clothsy as "Name, Colour") |
| `price` | Optional, ≥ 0, two decimals |
| `currency` | 3 letters, default `NGN` |
| `modes` | Any of `rack`, `avatar`, `photo` |
| colourway `id` | Same rules as product `id`, unique within the product |
| `hex_code` | Optional, like `#B9A3E3` |

### 6. List products

**Endpoint:** `GET /products?page=1&page_size=20&search=bomber&is_active=true`

Includes hidden products. `search` matches name, id and category.

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Products retrieved successfully.",
  "data": {
    "products": [ { "...": "admin product object" } ],
    "pagination": { "page": 1, "page_size": 20, "total": 1, "total_pages": 1 }
  }
}
```

### 7. Create a product

**Endpoint:** `POST /products`. **Success:** `201`.

```typescript
await adminRequest('/products', {
  method: 'POST',
  body: JSON.stringify({
    id: 'halo-bomber',
    name: 'Halo Bomber',
    description: 'Cropped satin bomber.',
    category: 'outerwear',
    price: 45000,
    sizes: ['S', 'M', 'L'],
    modes: ['rack', 'avatar', 'photo'],
    colourways: [
      { id: 'lilac', label: 'Lilac', hex_code: '#B9A3E3' },
      { id: 'sand', label: 'Sand', hex_code: '#D8C3A5' },
    ],
  }),
});
```

**Errors:** `409` id already used, `400` two colourways with the same id, `422` validation.

### 8. Get one product

**Endpoint:** `GET /products/{product_id}`. `404` if missing.

### 9. Update a product

**Endpoint:** `PATCH /products/{product_id}`. Send only what changes.

```json
{ "name": "Halo Bomber Jacket", "price": 47500, "is_active": false }
```

- `is_active: false` hides the product from the shop without deleting it.
- Changing `id` changes every `variant_id` of the product. Avoid it once a product is live.

### 10. Delete a product

**Endpoint:** `DELETE /products/{product_id}`. Deletes the product, all its colourways and
their pictures on Cloudinary. Past try-on records stay (they keep the old `variant_id`).
**Ask the admin to confirm first.**

---

## Colourway Endpoints

### 11. Add a colourway

**Endpoint:** `POST /products/{product_id}/colourways`. **Success:** `201`.

```json
{ "id": "midnight", "label": "Midnight", "hex_code": "#1B1F3B", "available": true, "sort_order": 2 }
```

`409` if the product already has that colour id.

### 12. Update a colourway

**Endpoint:** `PATCH /products/{product_id}/colourways/{colourway_id}`

```json
{ "available": false }
```

`available: false` turns off photo try-on for that colour (e.g. sold out) without losing its picture.

### 13. Delete a colourway

**Endpoint:** `DELETE /products/{product_id}/colourways/{colourway_id}`. Also deletes its
garment picture from Cloudinary.

---

## Garment Pictures

### 14. Upload a garment picture

**Endpoint:** `POST /products/{product_id}/colourways/{colourway_id}/garment-image`
(`multipart/form-data`, field `file`).

| Rule | Value |
|---|---|
| Formats | PNG, JPEG, WebP |
| Size | Up to 10 MB |
| Dimensions | At least 320 px on each side (768 px+ tall recommended) |
| Best results | The garment alone, front view, transparent or plain background |

```typescript
async function uploadGarment(productId: string, colourId: string, file: File) {
  const form = new FormData();
  form.append('file', file);
  return adminRequest(`/products/${productId}/colourways/${colourId}/garment-image`, {
    method: 'POST',
    body: form, // don't set Content-Type: the browser adds the boundary
  });
}
```

**Response (200)**

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Garment picture uploaded successfully.",
  "data": {
    "id": "lilac",
    "uuid": "0193f1d2-8a02-7d33-a4c1-7e2b9f0d1a22",
    "variant_id": "halo-bomber.lilac",
    "label": "Lilac",
    "hex_code": "#B9A3E3",
    "available": true,
    "garment_image_url": "https://res.cloudinary.com/<cloud>/image/upload/v1734870000/rackfit/garments/halo-bomber.lilac.png",
    "sort_order": 0,
    "created_at": "2026-12-22T06:40:00.000000+00:00",
    "updated_at": "2026-12-22T06:45:00.000000+00:00",
    "image": { "width": 1200, "height": 1600, "format": "png", "bytes": 482113 }
  }
}
```

- Uploading again **replaces** the picture. Clothsy gets the new one on the next try-on.
- The server places transparent pictures on white before sending them to Clothsy; upload the
  original, transparent PNGs are fine.
- **Errors:** `400` not an image / too small / too big, `404` product or colour not found,
  `413` over 11 MB, `502` Cloudinary upload failed (try again), `503` Cloudinary not
  configured on the server (`CLOUDINARY_URL` missing).

### 15. Remove a garment picture

**Endpoint:** `DELETE /products/{product_id}/colourways/{colourway_id}/garment-image`.
Photo try-on stops for that colour until a new picture is uploaded.

---

## Try-on Monitoring

Nothing here can identify a shopper: no session ids, photos or network addresses.

### 16. List try-ons

**Endpoint:** `GET /try-ons?page=1&page_size=20&status=failed&variant_id=halo-bomber.lilac&date_from=2026-12-01&date_to=2026-12-22`

All filters are optional. Dates are UTC, `date_to` is inclusive.

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Try-ons retrieved successfully.",
  "data": {
    "try_ons": [
      {
        "id": "1b0f6a4e-6c1c-4a35-9a0e-0d7b5f0c9a11",
        "variant_id": "halo-bomber.lilac",
        "title": "Halo Bomber, Lilac",
        "status": "failed",
        "failure_code": "GENERATION_FAILED",
        "simulated": false,
        "refunded": true,
        "created_at": "2026-12-22T06:50:00.000000+00:00",
        "finished_at": "2026-12-22T06:50:41.000000+00:00",
        "duration_seconds": 41.0
      }
    ],
    "pagination": { "page": 1, "page_size": 20, "total": 1, "total_pages": 1 }
  }
}
```

| Field | Meaning |
|---|---|
| `status` | `pending`, `ready`, `failed`, or `expired` (a ready result older than 23 h) |
| `failure_code` | One of the codes in the shop guide's error table, e.g. `TIMED_OUT` |
| `refunded` | The try was given back to the shopper's daily limit |
| `duration_seconds` | Start to finish |

### 17. Statistics

**Endpoint:** `GET /try-ons/stats?days=7` (1–90 days, UTC)

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Try-on statistics retrieved successfully.",
  "data": {
    "days": 7,
    "generated_at": "2026-12-22T07:30:00.000000+00:00",
    "series": [
      {
        "date": "2026-12-22",
        "started": 12, "ready": 9, "failed": 3, "timed_out": 1, "pending": 0, "simulated": 0,
        "credits_spent": 12, "credits_returned": 2, "credits_used": 10
      }
    ],
    "totals": {
      "started": 12, "ready": 9, "failed": 3, "timed_out": 1,
      "credits_spent": 12, "credits_returned": 2, "credits_used": 10
    },
    "failures_by_code": { "GENERATION_FAILED": 2, "TIMED_OUT": 1 },
    "speed": { "finished": 9, "average_seconds": 38.4, "within_target_share": 0.778, "target_seconds": 45 },
    "today": { "global_used": 12, "global_limit": 35, "mode": "live" }
  }
}
```

- **Cached for 60 seconds** per `days` value (they are heavy queries). `generated_at` says when
  the numbers were computed. `today` is always live.
- `series` has one entry per day, oldest first, including days with zeros. Good for a chart.
- **Credits:** `credits_spent` counts jobs Clothsy started; `credits_returned` counts failed
  jobs Clothsy refunded; `credits_used` = spent − returned. A timed-out job is not returned
  (Clothsy may still finish and charge it).
- `speed.within_target_share`: the product goal is **≥ 0.75** (three quarters within 45 s).
- `today.global_used / global_limit`: the whole site's try-ons today against the daily cap
  that protects the credits.

### 18. Clothsy credits

**Endpoint:** `GET /clothsy/account`

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Clothsy account retrieved successfully.",
  "data": { "mode": "live", "connected": true, "credits": 87, "scope": "account", "checked_at": "2026-12-22T07:30:00.000000+00:00" }
}
```

Cached for **30 seconds**; `checked_at` says when Clothsy was asked. `scope` is `"account"` (the
key uses the account balance) or `"key"` (the key has its own allowance).

In simulated or off mode: `connected: false`, `credits: null`. If Clothsy can't be reached:
`502` with `data.code` (e.g. `PROVIDER_NOT_CONFIGURED` usually means a bad key).

---

## Scenarios

### Scenario 1: Adding a new garment end to end
1. `POST /products` with `id: "halo-bomber"`, `modes: ["rack","avatar","photo"]` and two colourways.
2. The product appears in the shop list, but `photo_try_on` is `false` (no pictures yet).
3. `POST /products/halo-bomber/colourways/lilac/garment-image` with a transparent PNG.
4. `photo_try_on` becomes `true`; `halo-bomber.lilac` can now be tried on. `sand` still can't until it has a picture.
5. Remember the 3D assets for the rack come from the frontend build.

### Scenario 2: A colour sells out
`PATCH /products/halo-bomber/colourways/sand` with `{ "available": false }`. The shop stops
offering photo try-on for Sand at once. Set it back to `true` when restocked.

### Scenario 3: Taking a product down for a while
`PATCH /products/halo-bomber` with `{ "is_active": false }`. It disappears from
`GET /api/v1/products`; its data and pictures stay. Reactivate with `true`.

### Scenario 4: Shoes or accessories
Create them with `modes: ["rack"]` (or `["rack","avatar"]`). They never offer photo try-on,
even if a picture is uploaded.

### Scenario 5: Try-ons keep failing
`GET /try-ons/stats` shows `failures_by_code: { "GARMENT_REJECTED": 5 }` → Clothsy doesn't
accept that garment picture. Filter `GET /try-ons?status=failed` to find the `variant_id` and
upload a clearer picture. `PROVIDER_NOT_CONFIGURED` failures usually mean a bad Clothsy key.

### Scenario 6: Credits running low
Show `GET /clothsy/account` → `credits` on the dashboard home and warn below, say, 15.
Lower `TRYON_GLOBAL_DAILY_LIMIT` on the server to stretch the remaining credits.

### Scenario 7: A new team member
A super admin calls `POST /auth/admins` with their details and a temporary password; they sign
in and change it with `POST /auth/change-password`. When they leave,
`POST /auth/admins/{id}/deactivate` blocks them immediately.

### Scenario 8: The token expired mid-session
A call answers `401` → the client calls `POST /auth/refresh` → retries the call. If refresh
answers `401` too (7 days passed or the admin was deactivated), go to the login page.
