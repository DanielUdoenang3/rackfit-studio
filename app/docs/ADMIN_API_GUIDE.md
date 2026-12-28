# Admin Dashboard API Guide

This guide explains how the RackFit admin dashboard talks to the API: signing in, managing
products, colourways and garment pictures, and watching photo try-ons and Clothsy credits.

---

## Overview

| Area | What admins can do |
|---|---|
| **Auth** | Sign in, refresh the token, view and edit their profile, change password |
| **Admins** (super admin only) | List, create, activate and deactivate admins |
| **Products** | Create, import, list, search, edit, hide and delete products (sizes, measurements, fit, asset, rights) |
| **Colourways** | Add, edit, hide and delete the colours of a product |
| **Pictures** | Garment pictures for photo try-on, and display pictures for seller-added colours (Cloudinary) |
| **Try-ons** | List every photo try-on; daily statistics; credits used; speed |
| **Clothsy** | See how many credits are left |
| **Settings** | The flat delivery fee; whether designs need approval; what is connected |
| **Stock** | How many are left of each colour and size; what is running low |
| **Orders** | List, search, ship, deliver, cancel, record refunds |
| **Customers** | List and search (read only) |
| **Community designs** | Check reports, hide or publish designs |

### Products follow the shop's catalogue contract

Products are stored and served in **exactly the shape of the shop's catalogue contract**
(`productSchema` in the frontend's `src/domain/catalog/schema.ts`): camelCase fields, the same
enums and the same rules. What the admin saves is what the shop renders, with no translation in
between. If the dashboard is written in TypeScript, it can import that schema and its `Product`
type to build and check its forms.

```
Product "halo-bomber"  modes: rack · avatar · photo · fit
 ├── sizes:  m (chest 108 cm) · xxl (chest 132 cm)     → fit engine, A/B avatar compare
 ├── easeBands: chest 8–14 cm (critical)                → fit verdicts
 ├── asset: top · nylon · v1 · fitted m, xxl            → which 3D files the renderer loads
 ├── Colourway "lilac" → variant "halo-bomber.lilac" → garment picture ✅  photo: true  (try-on offered)
 └── Colourway "sand"  → variant "halo-bomber.sand"  → no picture yet  ❌  photo: false
```

Photo try-on is offered for a colour only when **all** of these are true:

1. The product is active (`isActive: true`).
2. Its `modes` include `"photo"` (never allowed for shoes or accessories: Clothsy documents garments only).
3. The colour is available (`available: true`).
4. The colour has a garment picture, which is what turns its `photo` flag on.

Every admin change clears the shop's product caches (the list, the product and its try-on lookup),
so changes show up at once on the server. Browsers may keep a copy for up to a minute.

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

In every path, `{product_id}` can be the product's `id` (e.g. `halo-bomber`) or its `uuid`, and
`{colourway_id}` the colour's `id` (e.g. `lilac`) or its `uuid`.

### The product object

Request bodies and replies use the catalogue shape. Admin replies add a few backend-only fields
(marked **admin**).

```json
{
  "id": "halo-bomber",
  "name": "Halo Bomber",
  "category": "tops",
  "summary": "Cropped satin bomber with a ribbed hem.",
  "material": "100% recycled nylon, polyester lining",
  "stretch": "none",
  "price": { "amount": 45000, "currency": "NGN", "placeholder": true },
  "hero": true,
  "fresh": false,
  "modes": ["rack", "avatar", "photo", "fit"],
  "colorways": [
    {
      "id": "lilac", "label": "Lilac", "hex": "#b9a3e3", "trimHex": "#2b2140", "available": true,
      "photo": true,
      "uuid": "0193f1d2-8a02-7d33-a4c1-7e2b9f0d1a22", "variantId": "halo-bomber.lilac",
      "garmentImageUrl": "https://res.cloudinary.com/<cloud>/image/upload/v1734/rackfit/garments/halo-bomber.lilac.png",
      "sortOrder": 0, "createdAt": "...", "updatedAt": "..."
    }
  ],
  "sizes": [
    { "id": "m", "label": "M", "system": "alpha", "provenance": "sample-spec", "available": true,
      "garment": { "chest": 108, "waist": 100, "length": 62, "sleeve": 61, "shoulder": 46 } },
    { "id": "xxl", "label": "XXL", "system": "alpha", "provenance": "sample-spec", "available": true,
      "garment": { "chest": 132, "waist": 124, "length": 68, "sleeve": 64, "shoulder": 52 } }
  ],
  "defaultSizeId": "m",
  "compareSizeIds": ["m", "xxl"],
  "easeBands": { "chest": { "min": 8, "max": 14, "critical": true } },
  "asset": { "kind": "top", "finish": "nylon", "version": 1, "coversFootCm": 0, "fittedSizeIds": ["m", "xxl"] },
  "rights": { "owner": "RackFit Studio", "license": "Original work" },
  "uuid": "0193f1d2-8a01-7c22-b1e3-2f9a6d4c8e10",
  "isActive": true,
  "sortOrder": 0,
  "createdAt": "2026-12-26T21:40:00.000000+00:00",
  "updatedAt": "2026-12-26T21:41:00.000000+00:00"
}
```

| Field | Rules |
|---|---|
| `id` | Lowercase letters, digits and single dashes, max 64. Unique. The public id |
| `name` | 1–120 characters (sent to Clothsy as "Name, Colour") |
| `category` | `tops`, `bottoms`, `shoes`, `accessories` |
| `summary`, `material` | Required text |
| `stretch` | `none`, `low`, `high`, or `null` when the seller has not said (the UI must not guess) |
| `tolerance` | Optional. How far a finished piece may differ, in cm, at each point: `{ "chest": 1.5 }`. Any `garment` point, > 0 and ≤ 10 |
| `stretchPercent` | Optional. `{ "across": 4, "along": 0 }`, each 0–200, `along` optional. Needs `stretch` as well |
| `toeShape` | Optional, shoes only: `round`, `almond`, `square`, `pointed` |
| `brandId` | Optional. **Send** `brandId`; replies have `brand: { id, name }`. An unknown brand answers `422` |
| `price` | `amount` ≥ 0 (2 decimals), `currency` 3 letters, `placeholder` true for a sample price |
| `hero`, `fresh` | Featured / shown as new |
| `modes` | Any of `rack`, `avatar`, `photo`, `fit`. `photo` is refused for shoes and accessories. `fit` needs at least one critical ease band |
| `sizes` | At least one. Each: `id` (unique), `label`, `system` (`alpha`, `EU`, `one-size`), `garment` measurements, optional `footLengthMm` (150–350, footwear) and `footWidthMm` (60–140, shoes only), `provenance` (`measured`, `sample-spec`, `estimated`), `available` |
| `garment` | Finished garment measurements in cm, all optional: `shoulder`, `chest`, `waist`, `hip`, `thigh`, `inseam`, `length`, `sleeve` (0 = sleeveless, ≤ 120), `bicep`, `cuff`, `hem`, `rise`. Each > 0 and ≤ 320. Circumferences are the full way around |
| `defaultSizeId` | Must be one of the sizes |
| `compareSizeIds` | Optional pair of sizes for the opening A/B comparison |
| `easeBands` | Per fit point: `{ min, max, critical }` with `min < max`, the intended garment-minus-body ease for this product |
| `asset` | `kind` (`top`, `trousers`, `skirt`, `shoe`, `headwear`, `eyewear`, `bag`), `finish` (`nylon`, `canvas`, `fleece`, `jersey`, `poplin`, `linen`, `twill`, `denim`, `corduroy`, `ripstop`, `suede`, `leather`, `mesh`, `knit`, `acetate`), `version` (bump when the 3D geometry changes), `coversFootCm` (0–40, footwear), `fittedSizeIds` (sizes with their own avatar geometry) |
| `rights` | `owner` and `license` of the product's imagery and assets |
| colour `hex`, `trimHex` | Like `#b9a3e3` (stored lowercase) |
| colour `photo` | **Read-only.** `true` exactly when the colour has a garment picture |
| colour `picture` | **Read-only.** Present when a colour picture is uploaded |
| `isActive`, `sortOrder` | **admin.** Hidden products are not served to the shop |

**Finer sizing** (`tolerance`, `stretchPercent`, `toeShape`, `brand`, `footWidthMm`): empty means nobody has
said, and the field is **left out** of replies, never `null`. Send `null` to clear one. `PATCH` replaces
`sizes` whole, so send back every `footWidthMm`, or it is gone.

Unknown fields are refused, so a typo never silently does nothing.

### 6. List products

**Endpoint:** `GET /products?page=1&page_size=20&search=bomber&category=tops&is_active=true`

Includes hidden products. `search` matches name, id and material.

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Products retrieved successfully.",
  "data": {
    "products": [ { "...": "product object" } ],
    "pagination": { "page": 1, "page_size": 20, "total": 1, "total_pages": 1 }
  }
}
```

### 7. Create a product

**Endpoint:** `POST /products` with a full product, including at least one colourway.
**Success:** `201`.

```typescript
await adminRequest('/products', {
  method: 'POST',
  body: JSON.stringify({
    id: 'halo-bomber',
    name: 'Halo Bomber',
    category: 'tops',
    summary: 'Cropped satin bomber with a ribbed hem.',
    material: '100% recycled nylon, polyester lining',
    stretch: 'none',
    price: { amount: 45000, currency: 'NGN', placeholder: true },
    modes: ['rack', 'avatar', 'photo', 'fit'],
    colorways: [
      { id: 'lilac', label: 'Lilac', hex: '#b9a3e3', trimHex: '#2b2140' },
      { id: 'black', label: 'Black', hex: '#111111', trimHex: '#333333' },
    ],
    sizes: [
      { id: 'm', label: 'M', system: 'alpha', provenance: 'sample-spec', garment: { chest: 108, length: 62 } },
      { id: 'xxl', label: 'XXL', system: 'alpha', provenance: 'sample-spec', garment: { chest: 132, length: 68 } },
    ],
    defaultSizeId: 'm',
    compareSizeIds: ['m', 'xxl'],
    easeBands: { chest: { min: 8, max: 14, critical: true } },
    asset: { kind: 'top', finish: 'nylon', version: 1, fittedSizeIds: ['m', 'xxl'] },
    rights: { owner: 'RackFit Studio', license: 'Original work' },
  }),
});
```

Colours keep the order they are sent in (or set `sortOrder`).

**Errors:** `409` id already used; `422` with the problems listed, e.g.

```json
{
  "status": "failure",
  "status_code": 422,
  "message": "Validation error.",
  "data": { "errors": [ { "field": "", "message": "defaultSizeId is not one of the sizes; a product that offers fit guidance needs at least one critical ease band" } ] }
}
```

### 8. Import products

**Endpoint:** `POST /products/import` with `{ "products": [ <product>, ... ] }` (up to 500).

Creates new products and replaces existing ones (matched by `id`). **Every product is checked
first; if any is invalid, nothing is saved** and the `422` lists the problems. Colours are matched
by `id`: existing ones keep their uploaded pictures, new ones are added, and colours missing from
the import are removed. The shop's own catalogue entries can be sent as they are: a colour's
`photo` and `picture` fields are accepted and ignored (they come from uploads).

```json
{ "status": "success", "status_code": 200, "message": "Imported 2 products.",
  "data": { "created": ["cloud-runner"], "updated": ["halo-bomber"], "prices_kept": ["halo-bomber"] } }
```

**A real price is never replaced by a sample one.** If a piece already has a real price
(`placeholder: false`) and the import sends a sample (`placeholder: true`), the real price stays and
the id is listed in `prices_kept`. Everything else on the piece is updated. Stock is not touched for
colours that stay. `tolerance`, `stretchPercent`, `toeShape` and `brandId` that are not sent are kept too.

On the server, the same import can load garment pictures from a folder in one step:

```bash
python -m app.scripts.import_catalogue catalogue.json --garments ./garments
```

`./garments` holds one picture per colour named `<product id>.<colour id>.png`
(or `.jpg` / `.webp`), e.g. `halo-bomber.lilac.png`. `--pictures ./pictures` does the same for
colour pictures.

### 9. Get one product

**Endpoint:** `GET /products/{product_id}`. `404` if missing.

### 10. Update a product

**Endpoint:** `PATCH /products/{product_id}`. Send only what changes (camelCase).

```json
{ "name": "Halo Bomber Jacket", "price": { "amount": 47500, "currency": "NGN", "placeholder": false } }
```

- Lists and objects (`sizes`, `easeBands`, `asset`, `price`, `rights`, `modes`) are **replaced whole**.
- The result must still pass every rule, e.g. replacing `sizes` with a set that no longer contains
  `defaultSizeId` is refused, and nothing changes.
- `"stretch": null` and `"compareSizeIds": null` clear those fields.
- `"isActive": false` hides the product from the shop without deleting it.
- Changing `id` changes every variant id of the product. Avoid it once a product is live.
- Bump `asset.version` whenever the 3D geometry changes, so no cached asset is mismatched.
- Colourways are not changed here: use their own endpoints.

### 11. Delete a product

**Endpoint:** `DELETE /products/{product_id}`. Deletes the product, its colours and all their
pictures on Cloudinary. Past try-on records stay. **Ask the admin to confirm first.**

---

## Colourway Endpoints

### 12. Add a colourway

**Endpoint:** `POST /products/{product_id}/colourways`. **Success:** `201`. Added at the end.

```json
{ "id": "midnight", "label": "Midnight", "hex": "#1b1f3b", "trimHex": "#0e1020", "available": true }
```

`409` if the product already has that colour id.

### 13. Update a colourway

**Endpoint:** `PATCH /products/{product_id}/colourways/{colourway_id}` with any of `id`, `label`,
`hex`, `trimHex`, `available`, `sortOrder`. `available: false` stops selling a colour (and photo
try-on for it) without losing its pictures.

### 14. Delete a colourway

**Endpoint:** `DELETE /products/{product_id}/colourways/{colourway_id}`. Also deletes its pictures.
A product keeps at least one colour (`400` for the last one).

---

## Pictures

Both kinds go to Cloudinary (`multipart/form-data`, field `file`): PNG, JPEG or WebP, up to 10 MB,
at least 320 px on each side. Uploading again replaces the picture.

```typescript
async function uploadPicture(productId: string, colourId: string, kind: 'garment-image' | 'picture', file: File) {
  const form = new FormData();
  form.append('file', file);
  return adminRequest(`/products/${productId}/colourways/${colourId}/${kind}`, { method: 'POST', body: form });
}
```

### 15. Upload a garment picture (photo try-on)

**Endpoint:** `POST /products/{product_id}/colourways/{colourway_id}/garment-image`

The picture Clothsy dresses the shopper in. **Uploading one turns the colour's `photo` on.** Best:
the garment alone, front view, transparent or plain background (transparent PNGs are placed on
white before they go to Clothsy). Stored as `<CLOUDINARY_FOLDER>/<product>.<colour>`.

```json
{
  "status": "success",
  "status_code": 200,
  "message": "Garment picture uploaded successfully.",
  "data": {
    "id": "lilac", "label": "Lilac", "hex": "#b9a3e3", "trimHex": "#2b2140", "available": true, "photo": true,
    "uuid": "...", "variantId": "halo-bomber.lilac",
    "garmentImageUrl": "https://res.cloudinary.com/<cloud>/image/upload/v1734870000/rackfit/garments/halo-bomber.lilac.png",
    "sortOrder": 0, "createdAt": "...", "updatedAt": "...",
    "image": { "width": 1200, "height": 1600, "format": "png", "bytes": 482113 }
  }
}
```

**Errors:** `400` not an image / too small, `404` product or colour not found, `413` over 11 MB,
`502` Cloudinary upload failed (try again), `503` Cloudinary not configured (`CLOUDINARY_URL`).

### 16. Remove a garment picture

**Endpoint:** `DELETE /products/{product_id}/colourways/{colourway_id}/garment-image`.
Turns `photo` off for that colour.

### 17. Upload a colour picture (shop display)

**Endpoint:** `POST /products/{product_id}/colourways/{colourway_id}/picture`

For a colour added by the seller, which has no rendered still. The shop receives it as the colour's
`picture`. Same rules and reply as the garment picture.

### 18. Remove a colour picture

**Endpoint:** `DELETE /products/{product_id}/colourways/{colourway_id}/picture`. `picture` is no
longer sent.

---

## Try-on Monitoring

Nothing here can identify a shopper: no session ids, photos or network addresses.

### 19. List try-ons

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

### 20. Statistics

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

### 21. Clothsy credits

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

## Settings

### 22. Shop settings

`GET /admin/settings` · `PATCH /admin/settings` (send only what changes)

```json
{
  "delivery_fee": 2500.0, "currency": "NGN", "designs_need_approval": false, "design_report_limit": 3,
  "updated_at": "2026-12-27T10:00:00+00:00",
  "connected": { "paystack": true, "paystack_live": false, "email": true, "pictures": true, "photo_try_on": "live" }
}
```

- **`delivery_fee`** is the flat fee in naira for every order. **Checkout stays closed until it is
  set.** `0` means free delivery. Orders already placed keep the fee they were placed with.
- `designs_need_approval`: `false` today, so designs go live at once. `true` holds new ones for an admin.
- `design_report_limit`: how many different people must report a design before it is hidden.
- `connected` is read only. Show a warning when something is `false`, or `paystack_live` is `false` in production.

---

## Stock

Every colour in every size has its own number. **A new product has none, so it is sold out until stock is set.**

### 23. A product's stock

`GET /admin/products/{id}/stock` · `PUT /admin/products/{id}/stock`

```json
{ "items": [ { "colour_id": "lilac", "size_id": "m", "quantity": 5 }, { "colour_id": "ink", "size_id": "l", "quantity": 2 } ] }
```

`PUT` sets exact numbers (after a count). Anything not listed is left alone. The reply has the whole grid:
`"stock": { "lilac": { "s": 0, "m": 5 } }`.

### 24. Add or remove

`POST /admin/products/{id}/stock/adjust` with `{ "colour_id", "size_id", "change": 10 }` (or `-2`).
Use this when a delivery arrives: it is safe while people are buying, because it adds to the current number.

### 25. Running low

`GET /admin/stock/low?at_most=5`: every colour and size with that many or fewer, lowest first.

```json
{ "items": [ { "product_id": "halo-bomber", "product_name": "Halo Bomber", "colour_id": "lilac",
               "colour_label": "Lilac", "size_id": "m", "size_label": "M", "quantity": 2 } ], "total": 1 }
```

---

## Orders

```
processing (placed, not paid) ──Paystack──▶ paid ──▶ shipped ──▶ delivered
     └───────────────▶ cancelled ◀───────────┴──────────┘
```

**Only Paystack can make an order `paid`.** An order nobody pays for within an hour is cancelled by
itself and its stock returns.

### 26. List and open

`GET /admin/orders?status=paid&search=RF-2612&needs_attention=true&page=1` · `GET /admin/orders/{id}`

`search` matches the order number, customer name or email. `data.counts` has the number in each
status, for tabs. Each order has everything the customer sees, plus `customer`, `payments`,
`admin_note`, `attention` and **`next_statuses`**: show a button for each.

```json
"customer": { "id": "0193...", "name": "Ada Obi", "email": "ada@example.com", "phone": null },
"payments": [ { "reference": "RF-261227-ABC123-4c1f", "status": "success", "amount": 107500.0, "currency": "NGN",
                "channel": "card", "created_at": "...", "paid_at": "..." } ],
"admin_note": null, "refund_note": null, "attention": null, "next_statuses": ["shipped", "cancelled"]
```

### 27. Move it along

`PATCH /admin/orders/{id}`

| Field | What |
|---|---|
| `status` | `shipped`, `delivered` or `cancelled`. Anything not in `next_statuses` answers `409 WRONG_STATUS` |
| `admin_note` | Private, e.g. a tracking number |
| `restock` | When cancelling: put the pieces back? Default yes, unless already shipped |
| `attention_resolved` | `true` clears the attention message |

**Emails to the customer:** one when the payment arrives, one when you set `delivered`. Never for an unpaid order.

### 28. Record a refund

Refunds are made **by hand in the Paystack dashboard**. Then write it down here:
`POST /admin/orders/{id}/refund` with `{ "note": "Refunded in Paystack", "amount": 92500 }`. `amount` defaults to
the full total. This moves no money.

### Orders that need attention

`attention` is set when a person must decide. Put a badge on `needs_attention=true`:

| Message starts with | What happened |
|---|---|
| Cancelled after payment | You cancelled a paid order: refund it |
| Paid after the order was cancelled | They paid too late and it could not be honoured: refund it |
| Paid twice | Two payments went through: refund the second, by its reference |
| Paystack received ... | The amount was not what was due. The order was not marked paid |

### 29. Customers

`GET /admin/customers?search=ada`: details, `paid_orders` and `total_spent`. Saved measurements are private and never shown.

```json
{ "customers": [ { "id": "0193...", "name": "Ada Obi", "email": "ada@example.com", "phone": null,
                   "paid_orders": 3, "total_spent": 142000.0, "created_at": "..." } ],
  "pagination": { "page": 1, "page_size": 20, "total": 1, "total_pages": 1 } }
```

---

## Community designs

### 30. List

`GET /admin/designs?reported=true` is the list to check. Also `status=pending|published|hidden`. Each has
its designer, `reports` (reason and note) and `open_reports`. Drafts are private and never listed.

```json
"status": "published", "hidden_reason": null,
"designer": { "id": "0193...", "name": "Ada Obi", "email": "ada@example.com" },
"reports": [ { "reason": "copied", "note": "This is my drawing.", "resolved": false, "created_at": "..." } ],
"open_reports": 1
```

### 31. Publish or hide

`POST /admin/designs/{id}/review` with `{ "action": "publish" }` or
`{ "action": "hide", "reason": "Uses a brand's logo" }`. The designer sees the reason and cannot publish
it again. Either choice settles its open reports.

---

## Brands and size charts

A chart says which **body** a brand makes a size for. It is not `garment`, which says how large the piece is.

| Request | What it does |
|---|---|
| `GET /admin/brands` | Every brand with its charts, and `products`: how many pieces carry it |
| `POST /admin/brands` | `{ "id": "rackfit", "name": "RackFit" }`. `409 BRAND_EXISTS` when the id is taken |
| `PATCH /admin/brands/{id}` | `{ "name": "..." }`. The id never changes |
| `PUT /admin/brands/{id}/sizes` | Replaces the whole chart of one category and cut. An empty `sizes` list removes it |
| `DELETE /admin/brands/{id}` | `409 BRAND_IN_USE` while a product still has it |

```json
{ "category": "shoes", "cut": "unisex", "sizes": [ { "label": "42", "footLengthMm": 268, "footWidthMm": 101 } ] }
{ "category": "tops", "cut": "woman", "sizes": [ { "label": "S", "body": { "chest": { "min": 82, "max": 88 } } } ] }
```

- `cut`: `woman`, `man` or `unisex`. Send sizes **small to large**; that order is kept.
- `body`: `chest`, `waist`, `hip`, `shoulder`, `inseam`, in cm, with `min` below `max`. Foot numbers are for shoes only.
- Every reply is `{ "brand": { "id", "name", "charts": [...] } }`. Shoppers read it at `GET /brands/{id}`.

---

## Scenarios

### Scenario 1: Moving the shop's existing catalogue into the backend
1. Export the shop's products (the objects its `productSchema` validates) to `catalogue.json`,
   and its garment pictures to a folder as `<product>.<colour>.png`.
2. Run `python -m app.scripts.import_catalogue catalogue.json --garments ./garments` on the server,
   or send the JSON to `POST /products/import` and upload pictures one by one.
3. Every product is checked first; fix any listed problem and run it again (it is safe to repeat).
4. `GET /api/v1/products` now returns the catalogue; colours with pictures have `photo: true`.

### Scenario 1b: Adding a new garment end to end
1. `POST /products` with the product, its sizes (with measurements), ease bands, asset and two colours.
2. It appears in the shop, but each colour has `photo: false` (no garment pictures yet).
3. `POST /products/halo-bomber/colourways/lilac/garment-image` with a transparent PNG.
4. Lilac now has `photo: true` and can be tried on. Sand can't until it has a picture.
5. Add the product's 3D files to the frontend build, matching `asset.kind` and `asset.version`,
   before it can appear on the 3D rack or the avatar.

### Scenario 2: A colour sells out
`PATCH /products/halo-bomber/colourways/sand` with `{ "available": false }`. The shop stops
offering photo try-on for Sand at once. Set it back to `true` when restocked.

### Scenario 3: Taking a product down for a while
`PATCH /products/halo-bomber` with `{ "isActive": false }`. It disappears from
`GET /api/v1/products`; its data and pictures stay. Reactivate with `true`.

### Scenario 4: Shoes or accessories
Create them with `category: "shoes"` (or `"accessories"`) and `modes: ["rack", "avatar"]`; for
shoes give each size a `footLengthMm` and the asset a `coversFootCm`. The `photo` mode is refused
for them, so they never offer photo try-on.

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

### Scenario 8: Opening the shop for the first time
Until the pieces are in the database, `POST /cart/items` answers `404 PIECE_NOT_FOUND` for everything.

1. Import the catalogue (`POST /admin/products/import`, or **Add the studio pieces** in the dashboard).
2. Give each piece its real price. **A sample price, or one not in `NGN`, cannot be bought**
   (`409 NOT_PRICED`): `PATCH /admin/products/{id}` with
   `{ "price": { "amount": 45000, "currency": "NGN", "placeholder": false } }`.
3. `PUT /admin/products/{id}/stock` for each piece. Stock starts at 0 (`409 SOLD_OUT`).
4. `PATCH /admin/settings` `{ "delivery_fee": 2500 }`. Without it checkout answers `503 CHECKOUT_CLOSED`.

One command does all four through this API, and is safe to run again:

```bash
python app/scripts/open_shop.py catalogue.json --email you@example.com \
    --stock 10 --delivery-fee 2500 --use-catalogue-prices
python app/scripts/check_shop.py catalogue.json      # Says what is still missing
```

If the live API cannot be reached from your computer, fill the database in `.env` directly instead:
`python -m app.scripts.populate_db catalogue.json --stock 10 --delivery-fee 2500 --use-catalogue-prices`.

`--use-catalogue-prices` sells at the prices written in `catalogue.json`. Leave it out to set prices
yourself: pieces without a real price are then left without stock. It asks for the admin password.

### Scenario 9: An order from start to finish
Filter `status=paid`, pack it, `PATCH` `{ "status": "shipped", "admin_note": "GIG 123" }`, then `{ "status": "delivered" }` when it
arrives. The customer gets the delivered email.

### Scenario 10: The token expired mid-session
A call answers `401` → the client calls `POST /auth/refresh` → retries the call. If refresh
answers `401` too (7 days passed or the admin was deactivated), go to the login page.
