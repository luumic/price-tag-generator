# Price Tag Generator

A FastAPI backend that renders price tags from configurable templates into printable A4 PDFs,
with a Russian-language visual template editor (drag-and-drop, inline PDF preview, sign-in).

The architecture decisions are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Project layout

```
app/
  main.py                 app factory, error handlers, startup checks
  config.py               settings (env vars with APP_ prefix)
  dependencies.py         dependency providers
  errors.py               shared error types
  formatting.py           value formatters for templates (e.g. thousands)
  auth.py                 sign-in: one configured account, signed session cookie
  api/                    HTTP endpoints (incl. auth, preview, editor pages)
  web/                    the editor: login.html, editor.html, static/ (plain JS and CSS)
  models/                 Pydantic models: product, template
  services/               catalog, template validation and store, layout, printing
    render/               fonts, text fitting, QR codes, composition, PDF drawing
templates/                one <id>.json per price tag design
assets/                   shared artwork (PNG/SVG) referenced by templates
samples/                  products.json catalog and the reference PDFs
fonts/                    bundled Noto Sans (SIL Open Font License, see fonts/OFL.txt)
docs/                     architecture decisions
deploy/                   HTTPS deployment override (Caddy) for a Docker host
tests/                    pytest suite
```

## Run with Docker Compose

```bash
cp .env.example .env      # then set APP_ADMIN_PASSWORD and APP_SESSION_SECRET
docker compose up --build
```

- Editor: http://localhost:8000/editor (sign in with `APP_ADMIN_USERNAME` / `APP_ADMIN_PASSWORD`)
- API: http://localhost:8000, interactive docs: http://localhost:8000/docs
- Another host port: set `APP_PORT` in `.env`.

`templates/` is mounted from the host, so templates created or edited in the editor survive container recreation and rebuilds (`docker compose up -d --force-recreate`). `assets/` and `samples/` are mounted too, so they can be changed without a rebuild. The container runs as uid 1000; on a Linux host whose user has another uid, make `templates/` writable for uid 1000 (`sudo chown 1000 templates`).

Credentials and the session secret are read from `.env`, which is git-ignored and never copied into the image. Without `APP_ADMIN_PASSWORD` nobody can sign in: templates can still be read and printed, but not created or edited.

To run the tests in Docker:

```bash
docker compose --profile test run --build --rm tests
```

## Run locally

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env      # set APP_ADMIN_PASSWORD and APP_SESSION_SECRET
uvicorn app.main:app --reload
```

Open http://localhost:8000/editor.

## Tests

```bash
pytest                                            # locally
docker compose --profile test run --build --rm tests   # in Docker
```

The suite covers template validation, layout, text fitting, rendering (QR codes are decoded back from the PDFs), the print API, and the editor's backend:

- `tests/test_auth.py`: sign-in and sign-out; every write (create, update, preview) is refused with `401` when signed out, with a forged, tampered or expired cookie, and with `403` from another origin; reading and printing stay open.
- `tests/test_editor_api.py`: update keeps every other template field and the field bindings, the ID cannot change, unknown ID gives `404`, an existing ID on create gives `409`, a failed update leaves the old file in place and printable, preview never creates or changes a file, and the acceptance flow: the installment amount of `installment-tariff` is moved, previewed (saved file unchanged), saved, reopened and printed at the same position as in the preview.

Tests use their own temporary folders and credentials; they never touch `templates/` or `.env`.

## Configuration

Settings are read from environment variables or a `.env` file (see `.env.example`):

| Variable            | Default                  |
|---------------------|--------------------------|
| `APP_DEBUG`         | `false`                  |
| `APP_PRODUCTS_FILE` | `samples/products.json`  |
| `APP_TEMPLATES_DIR` | `templates`              |
| `APP_ASSETS_DIR`    | `assets`                 |
| `APP_MAX_TAGS_PER_REQUEST` | `5000`            |
| `APP_ADMIN_USERNAME` | `admin`                 |
| `APP_ADMIN_PASSWORD` | not set: sign-in disabled |
| `APP_SESSION_SECRET` | not set: random per start, sessions end on restart |
| `APP_SESSION_MAX_AGE_SECONDS` | `28800` (8 hours) |
| `APP_COOKIE_SECURE`  | `false`; set `true` behind HTTPS |
| `APP_PORT` (Compose only) | `8000`             |

## Endpoints

| Method | Path                       | Description                                              |
|--------|----------------------------|----------------------------------------------------------|
| GET    | `/health`                  | Health check                                             |
| GET    | `/api/products`            | List products                                            |
| GET    | `/api/products/{id}`       | Get one product                                          |
| GET    | `/api/templates`           | List available templates and report invalid template files |
| GET    | `/api/templates/{id}`      | Get one template (as stored, for editing)                |
| POST   | `/api/templates`           | 🔒 Create a template: `201` saved, `422` invalid (errors per field), `409` id exists |
| PUT    | `/api/templates/{id}`      | 🔒 Replace a template with a complete new version: `200`, `422` (old version kept), `404` unknown id |
| POST   | `/api/preview`             | 🔒 `{"template": <draft>, "product_id": "..."}` → one tag as an inline PDF; saves nothing |
| POST   | `/api/print`               | Generate the price tags as a downloadable A4 PDF          |
| POST   | `/api/auth/login`          | `{"username", "password"}` → session cookie (`401` if wrong) |
| POST   | `/api/auth/logout`         | End the session                                           |
| GET    | `/api/auth/me`             | Current user, or `401`                                    |
| GET    | `/api/editor/fields`       | Product fields and formatters a template can use          |
| GET    | `/api/qr.svg?data=...`     | 🔒 QR code for the editor canvas, generated on request    |
| GET    | `/login`, `/editor`        | The editor's pages                                        |

🔒 requires sign-in. Reading templates and printing stay open, so the print API is unchanged for existing clients. Writes are also refused from another origin (`403`); the session cookie is `HttpOnly` and `SameSite=Strict`.

## Printing

```bash
curl -o tags.pdf -H "Content-Type: application/json" http://localhost:8000/api/print -d '{
  "template_id": "minimal",
  "items": [
    { "product_id": "samsung-galaxy-s25-fe-128-white", "copies": 2 },
    { "product_id": "apple-iphone-18-pro-max-256-burgundy", "copies": 1 }
  ],
  "margin_mm": 10, "gap_x_mm": 0, "gap_y_mm": 0, "cut_lines": true
}'
```

Tags are placed left to right, then row by row, adding A4 pages as needed, in the order requested. `margin_mm`, `gap_x_mm` and `gap_y_mm` are optional (defaults 10, 0, 0) and always in millimetres. `cut_lines` (default `true`) draws dashed guides on the tag edges.

Before rendering, the whole request is checked and **every** problem is returned together with `422`. Problems include unknown products, missing product values the template uses (e.g. `qr_data` for a design with a QR code), text that does not fit even at `min_font_size_pt`, a tag too large for the margins, or more than 5,000 tags in total (`APP_MAX_TAGS_PER_REQUEST`):

```json
{ "detail": { "message": "the request cannot be printed", "errors": [
  { "reason": "missing value", "product_id": "samsung-galaxy-s25-fe-128-white",
    "element": "elements[2]", "field": "qr_data" }
] } }
```

## Template editor

http://localhost:8000/editor, after signing in. Russian interface, plain HTML/CSS/JS served by the API.

- **Choose** a saved template in «Шаблон», or **«Создать»** a new one (ID, name, mm or cm, size).
- **Товар**: pick a real product; the canvas shows its name, prices and QR code. Bound values are underlined; the template keeps the binding (e.g. `price_with_tariff` with the `thousands` format), never the example value.
- **Add** «Текст», «Цена» (bound to the price) or «QR-код» (generated from the product's `qr_data` on every render; no image is stored). Supplied designs open with their images and stacks; a stack moves as one group.
- **Move** elements by dragging, with the arrow keys (Shift for bigger steps), or by typing X/Y in the panel. Positions are stored in the template's unit, rounded to 0.1 mm or 0.01 cm; the canvas only scales them, so browser zoom or window size never changes saved coordinates. Moving changes only `x` and `y`.
- **«Предпросмотр»** sends the draft and product to `/api/preview`, which validates them with the same rules and renders with the same renderer as printing, and shows the PDF inline. A badge says when the draft has changed since the last preview.
- **«Сохранить»** creates or updates the template. Errors appear next to the field, on the element and in a list; the draft stays open. If the session expires, the draft is kept in the tab and restored after signing in again.

The canvas approximates text fitting; the preview is exact.

## Deployment

The repository has no hosting target configured, and deploying needs access to a server (or a container host) and a domain. With those, on any Linux server with Docker:

1. Point a DNS record (e.g. `tags.example.com`) at the server; open ports 80 and 443.
2. Copy the project, then `cp .env.example .env` and set `APP_ADMIN_PASSWORD`, `APP_SESSION_SECRET` and `SITE_ADDRESS=tags.example.com`.
3. `sudo chown 1000 templates` so the container can save templates.
4. `docker compose -f docker-compose.yml -f deploy/docker-compose.deploy.yml up -d --build`

Caddy obtains the HTTPS certificate and proxies to the API, which is not exposed directly; `APP_COOKIE_SECURE=true` is set by the override. Templates stay in `templates/` on the server. Check: open `https://tags.example.com/editor`, sign in, save a template, reload and reopen it.

## Bundled designs

| Template id          | Size          | Reference               |
|----------------------|---------------|-------------------------|
| `qr-compact`         | 2.5 × 2.8 cm  | `samples/qr (19).pdf`   |
| `installment-tariff` | 84 × 67.5 mm  | `samples/qr (21).pdf`   |
| `smartphone-bundle`  | 60 × 85 mm    | `samples/qr (23).pdf`   |
| `minimal`            | 50 × 30 mm    | minimal test template   |

Icons used by the designs are original SVGs in `assets/icons/`.

## Adding a template

Put `templates/<id>.json` in the folder; it is picked up on the next request, without a restart. Or use the editor, or `POST` it to `/api/templates` while signed in. In both cases the template is validated the same way. Each error names the template and the exact field, for example `elements[2].font_size_pt`.

Minimal example (all geometry in the template's `unit`; font sizes in points):

```json
{
  "schema_version": 1,
  "id": "minimal",
  "name": "Minimal",
  "unit": "mm",
  "size": { "width": 50, "height": 30 },
  "elements": [
    { "type": "text", "x": 2, "y": 2, "width": 46, "height": 8,
      "overflow": "wrap", "max_lines": 2, "font_size_pt": 8, "min_font_size_pt": 6,
      "bold": true, "align": "center", "content": [{ "field": "name" }] },
    { "type": "stack", "x": 2, "y": 12, "width": 30, "height": 8, "gap": 1,
      "children": [
        { "type": "text", "font_size_pt": 12, "bold": true,
          "content": [{ "field": "price_with_tariff", "format": "thousands" }] },
        { "type": "text", "font_size_pt": 12, "content": "₸" }
      ] },
    { "type": "qr", "x": 34, "y": 12, "size": 16 }
  ]
}
```

Element types: `text`, `image`, `qr`, `rect`, `ellipse`, `stack`.
