# Architecture

The service generates price tags as a printable A4 PDF. The client chooses a design (template), selects products, and specifies how many copies of each tag to print.

This document records the architecture decisions. The **core decisions** (1–14) define the system. The **detailed rules** (15–30) settle edge cases within them.

---

## Core decisions

### 1. PDF rendering
Use ReportLab to generate A4 pages. Draw each tag at the physical size defined in its template so it prints at the intended dimensions.

### 2. Template layout
Give each element a position within the tag. For elements that need to stay together, support a horizontal **stack**. For example, if a price changes from `9 990` to `414 990`, the currency symbol moves with the price and keeps the same gap.

### 3. Units and coordinates
Each template declares one unit, either millimetres (`mm`) or centimetres (`cm`), for dimensions, positions and spacing. Positions are measured from the top-left corner of the tag, with x increasing to the right and y increasing downward. Font sizes are in points. Conversion to PDF coordinates happens inside the renderer.

### 4. Product fields
Templates can combine fixed text with values from the product data. For example, a template can display `installment.monthly_payment` followed by `₸/month`. Number formatting is supported, so `69166` can appear as `69 166`. The prices and installment amounts already in the product data are used as given.

### 5. Template structure
Templates are validated with Pydantic. Each template has a unique `id`, a `schema_version` starting at `1`, a `unit`, tag dimensions and a list of `elements`. Each element declares its `type`, such as `text`, `image`, `qr` or `stack`. The type determines which fields the element requires.

### 6. Template storage
Each template is stored as a separate JSON file in the `templates/` folder. The first three designs use `qr (19).pdf`, `qr (21).pdf` and `qr (23).pdf` as visual references. The service discovers templates from the folder. Adding a fourth design that uses existing element types requires only its JSON file and any new artwork.

### 7. Product data
Products are read from `samples/products.json` and looked up by `id`. The existing fields supply product names, prices, installment terms, tariff details and QR URLs. In the first version this file serves directly as the product catalog.

### 8. Page layout
The template controls the size of one tag. The print request can override the default page margins and the gaps between tags. Tags are placed from left to right, then continue on the next row. Another A4 page is added when necessary. If a single tag cannot fit within the margins at its declared size, the service returns a layout error.

### 9. Print requests
Each request contains one `template_id` and a list of products. Each entry specifies a `product_id` and a positive integer `copies`. For example, requesting two Samsung tags and one iPhone tag produces one PDF with three tags in the selected design, in the requested order.

```json
{
  "template_id": "installment",
  "items": [
    { "product_id": "samsung-galaxy-s25-fe-128-white", "copies": 2 },
    { "product_id": "apple-iphone-18-pro-max-256-burgundy", "copies": 1 }
  ]
}
```

### 10. Fonts
An open-licence font is bundled with the project and embedded in the PDF. The regular and bold styles used by the templates must support the Russian and Kazakh text in the samples, as well as the tenge symbol `₸`.

### 11. Images and icons
Shared artwork such as logos and icons is stored in the `assets/` folder. Templates reference PNG or SVG files by a path relative to that folder and specify where and at what size the artwork appears.

### 12. QR codes
The URL is kept in the product's existing `qr_data` field. When the selected template includes a QR element, the code is generated from that URL in memory and drawn directly into the PDF as vector squares. A clear margin is left around it so it scans reliably. No QR image or separate database record is stored.

### 13. PDF response
The PDF is generated during the print request and returned as a downloadable `application/pdf` response. The endpoint is synchronous, so FastAPI runs rendering in its thread pool. A background queue can be considered later if real print jobs take too long.

### 14. Errors
Each template is validated when it is loaded or uploaded. Errors report the template ID and the exact field that needs fixing. Before printing, the service checks the product IDs, copy counts, page layout and the fields used by the selected template. For example, if a design includes a QR code and the Samsung product has no `qr_data`, the error identifies that product and field. A design without a QR element can still print the same product.

---

## Detailed rules

### 15. Text overflow
Each text element supports `overflow: "single_line"` or `overflow: "wrap"`, with `"single_line"` as the default. Templates use `"wrap"` for product names and descriptions and `"single_line"` for prices and installment amounts.

- `"wrap"` breaks the text across lines up to the element's `max_lines`.
- If the text still overflows, the font size is reduced, down to `min_font_size_pt`. This applies to both modes: a `"single_line"` element may shrink too.
- A `"single_line"` element rejects explicit line breaks.
- Example: in sample 21 the `ай/мес` label uses `"wrap"` with `max_lines: 2`, so it sits on two lines next to the single-line payment amount.
- If the text still cannot fit, the error is reported before printing (see rule 27), identifying the product and the template element.
- A price is never truncated.

### 16. Stack alignment
A stack supports `left`, `center` and `right` alignment within its declared width. The whole group, including gaps, is measured before it is positioned. In sample 21, the payment amount, installment term and unit stay centred together as the values change.

### 17. Tag edges
Drawing is clipped to each tag's boundary so artwork cannot spill onto a neighbouring tag. Decorative artwork may extend past the edge, as in sample 23. Text and the full QR code, including its clear margin, must fit inside the tag.

### 18. Invalid templates at startup
The service starts with all valid templates. If a file is invalid, the service logs its filename and validation errors and marks that template unavailable. The other designs remain printable.

### 19. Cut lines
`cut_lines` is a print-request option. It defaults to `true`, to match the samples. When enabled, dashed guides are drawn along the tag edges without changing the tag dimensions or spacing.

### 20. QR size
The declared QR size includes a quiet zone of at least four modules on every side. The configured size is therefore the full space the template must reserve. The QR code is generated from `qr_data` during rendering and kept in memory only.

### 21. Drawing units
Font sizes and stroke widths are in points, with explicit field names such as `font_size_pt` and `stroke_width_pt`. Positions, dimensions, gaps and corner radii use the template's unit (millimetres or centimetres).

### 22. Template IDs
The same ID rules apply to templates discovered in the folder and to uploaded templates.

- The `id` must fully match `[a-z0-9][a-z0-9-]*` and be at most 64 characters long. This prevents path traversal, avoids case collisions on case-insensitive filesystems and keeps filenames within OS limits.
- The filename must equal `<id>.json`. For example, `installment.json` must declare the ID `installment`.
- Windows reserved device names (`con`, `prn`, `aux`, `nul`, `com0`–`com9`, `lpt0`–`lpt9`) are rejected on every platform, e.g. `con.json`.
- An ID mismatch, a disallowed ID or a duplicate ID is reported as a validation error.

### 23. Template discovery
In the first version, the templates folder is rescanned when listing templates and when starting a print request. A newly added or edited file is available on the next request. One validated version of the selected template is used for the entire PDF.

### 24. Print limits and QR performance
Each request is limited to 5,000 tags, and the limit is configurable. The limit applies to the **sum of all copies**, and an oversized request is rejected before rendering.

5,000 is a starting value. It is to be benchmarked with QR-heavy templates, because vector QR codes are the most expensive part of rendering. If needed, one QR drawing is reused for identical copies within the same print job. Generated QR codes are kept in memory only.

### 25. Asset paths
Only paths relative to `assets/` are accepted. Each path is resolved, including symlinks, and checked to point to a file inside that directory before it is opened. Missing or disallowed assets are reported as template validation errors.

### 26. Template loading and upload
Templates can be loaded from the `templates/` folder or uploaded through `POST /api/templates`, and both paths apply the same validation rules.

- A valid upload is saved as `templates/<id>.json` and is available for printing on the next request, with no restart.
- Each upload is saved completely before it becomes available for printing. A partially written file is never visible to print requests.
- An invalid upload returns the specific validation errors.
- If the ID already exists, the service returns `409 Conflict` and keeps the existing template unchanged.
- If two valid uploads with the same new ID arrive at the same time, exactly one succeeds. The other receives `409 Conflict`.
- Docker Compose mounts the `templates/` directory, so uploaded templates survive container recreation.
- In a shared deployment, uploads are restricted to authorized users.

### 27. Validation errors
Before rendering, the service checks every selected product against the chosen template and returns all detected errors together, not only the first.

- Each error identifies the product, the template element and the reason.
- Each issue is reported once, even if the client requested multiple copies of the same tag.

### 28. Print units
- `margin_mm` sets the margin on all four sides of the page. Default: `10`.
- `gap_x_mm` and `gap_y_mm` set the horizontal and vertical spacing between tags. Both default to `0`, so spacing can differ in each direction.
- All three values must be non-negative. They are always in millimetres, even when the template uses centimetres.

### 29. Product fields
- The product `id` is required and must be unique in the catalog.
- Fields used for display, including `qr_data`, may be absent. When present, their types are validated.
- The selected template's required values are checked before printing (see rule 27).

### 30. API endpoints
All application endpoints live under `/api`. The initial backend work covers:

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/templates` | List available templates and report unavailable ones |
| POST | `/api/templates` | Upload a new template (rule 26) |
| POST | `/api/print` | Generate a PDF (rules 8, 9, 13) |

Later additions: `PUT /api/templates/{id}` (rule 31), `POST /api/preview` (rule 32), `/api/auth/*` (rule 33), and `/api/editor/fields` and `/api/qr.svg` for the editor (rule 34).

---

## Implementation plan

**Incremental testing.** When the layout engine and renderer are built, a minimal valid test template comes first. It verifies dimensions and pagination before the three sample designs are reproduced.

**Agreed bonus features**, after the required scope:
- updating an existing template;
- previewing unsaved template edits;
- login, restricting uploads and edits to authorized users.

These are implemented as rules 31–34.

---

## Editor, preview and sign-in

### 31. Template updates
`PUT /api/templates/{id}` replaces an existing template with a complete new version. It returns 404 for an unknown ID; `POST` keeps returning 409 for an existing one, so creating and updating stay distinct. The ID cannot change. The draft gets the same validation as an upload (rule 26). The file is replaced atomically (a temporary file, then a rename) only after validation passes, so a failed update leaves the previous template in place and printable. The file is stored as sent; `GET /api/templates/{id}` returns the keys the file sets, so explicit `null` values survive a round trip.

### 32. Draft preview
`POST /api/preview` takes `{"template": <draft>, "product_id": ...}`. It validates the draft with the template rules and the pre-print checks (rule 27), then renders it with the print renderer on a page the size of one tag plus a 5 mm margin. The PDF is returned with `Content-Disposition: inline`. Preview never writes to the template store. Errors use the same field paths as uploads, so the editor can place them next to the element.

### 33. Sign-in
There is one editor account, configured with `APP_ADMIN_USERNAME` and `APP_ADMIN_PASSWORD`. The session is an `HttpOnly`, `SameSite=Strict` cookie holding the username and an expiry, signed with HMAC-SHA256 using `APP_SESSION_SECRET`. Creating, updating and previewing templates, and the editor's QR images, require a session; the backend returns 401 otherwise. Writes from another origin are refused with 403. Reading templates and `POST /api/print` stay open, so the print API is unchanged. Secrets come only from the environment or `.env`; neither is committed nor copied into the image.

### 34. Visual editor
The editor is a Russian-language page served by the API (`/login`, `/editor`, plain HTML/CSS/JS). It edits the template JSON in place: moving an element changes only its `x` and `y`, so bindings, formats and every other property are preserved. Positions are kept in the template's unit and rounded to 0.1 mm or 0.01 cm. The canvas multiplies them by a single pixels-per-unit scale, so zoom and window size never affect saved values. The canvas shows real product values and QR codes generated on request (`/api/qr.svg`), and approximates text fitting. The preview (rule 32) is the exact result.
