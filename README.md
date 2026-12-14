# Bisleri Gate Entry App

A digital gate-entry management system for Bisleri plant and warehouse operations. It records every Finished Goods (FG) and Raw Materials (RM) vehicle movement — Gate-In and Gate-Out — replacing manual paper gate registers, and adds a Gate Pass module (returnable / non-returnable material passes), a Co-Packer quality-capture module, RPA dashboards, and IBM WatsonX OCR for automated document reading.

The backend is a FastAPI service backed by PostgreSQL; the frontend is a single Expo React Native codebase that runs both as a web app (desktops) and on Android tablets. The system integrates with the Mfabric ERP feed to validate documents (Delivery Challans, Invoices, Transfer Orders, RGP) against vehicles at the gate.

---

## Table of Contents

- [Tech Stack](#tech-stack)
- [Architecture](#architecture)
- [Project Structure](#project-structure)
- [Modules](#modules)
- [User Roles & Access Model](#user-roles--access-model)
- [Authentication & Authorization](#authentication--authorization)
- [Data Model](#data-model)
- [API Surface](#api-surface)
- [Mfabric ERP Sync](#mfabric-erp-sync)
- [Prerequisites](#prerequisites)
- [Backend Setup](#backend-setup)
- [Frontend Setup](#frontend-setup)
- [Environment Configuration](#environment-configuration)
- [Database Setup & Migrations](#database-setup--migrations)
- [Running the App](#running-the-app)
- [Testing](#testing)
- [Logging & Error Handling](#logging--error-handling)
- [Network & Deployment](#network--deployment)
- [Supported Devices](#supported-devices)
- [Developer Notes & Conventions](#developer-notes--conventions)

---

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React Native + Expo (Expo Router), runs on web + Android |
| Backend | FastAPI (Python 3.10+), Uvicorn ASGI server |
| Database | PostgreSQL 14+ |
| ORM | SQLAlchemy 2.x |
| Validation | Pydantic v2 / pydantic-settings |
| Auth | JWT (python-jose) + password hashing (passlib / bcrypt) |
| Background jobs | APScheduler (Mfabric sync on an interval) |
| OCR | IBM WatsonX (llama-4-maverick via IBM Cloud) |
| ERP integration | Mfabric staging tables + data-sync service |
| Reverse proxy | Nginx (TLS termination, path routing) |
| Tests | pytest + Starlette TestClient (SQLite-backed) |
| Secondary dashboards | `dashboard-web/` — separately built static bundle for RPA / load analytics |

---

## Architecture

Two independently deployable pieces behind one Nginx reverse proxy:

- **`bisleri-backend/`** — the FastAPI application. Owns the database, authentication, all business logic, the Mfabric sync scheduler, and the WatsonX OCR calls. Stateless HTTP; every request carries a JWT.
- **`gate-entry-app/`** — the Expo React Native client. One codebase serves the browser (Expo web) and Android tablets (Expo Go / dev client). It holds no business rules of its own — every action is validated server-side; the UI only reflects what the API permits.

The client never touches the database directly. All reads and writes go through the API, which is the single authority for access control, validation, and data integrity.

---

## Project Structure

```
Bisleri-Gate-Entry-App/
│
├── bisleri-backend/                     # FastAPI backend
│   ├── app/
│   │   ├── main.py                      # App entry: FastAPI() config, CORS, router
│   │   │                                # registration, APScheduler lifespan, logging
│   │   ├── auth.py                      # JWT create/verify, password hashing,
│   │   │                                # get_current_user dependency (per-request checks)
│   │   ├── config.py                    # Settings from .env (pydantic-settings)
│   │   ├── database.py                  # SQLAlchemy engine, session factory, Base, get_db
│   │   │
│   │   ├── models/                      # SQLAlchemy ORM tables
│   │   │   ├── users.py                 # UsersMaster, LocationMaster
│   │   │   ├── insights.py              # InsightsData (FG gate-entry log)
│   │   │   ├── raw_materials.py         # RawMaterialsData (RM gate-entry log)
│   │   │   ├── documents.py             # DocumentData + Mfabric staging tables
│   │   │   ├── gate_pass.py             # Gate Pass header/line/event/sequence/party/
│   │   │   │                            # item/cancel-reason/location + UserGatePassLocation
│   │   │   └── copacker.py              # CopackerEntry, CopackerLocation, sessions
│   │   │
│   │   ├── routers/                     # HTTP route handlers (one module per area)
│   │   │   ├── auth.py                  # POST /login, POST /logout
│   │   │   ├── gate.py                  # FG gate-entry creation (batch / manual / multi-doc)
│   │   │   ├── insights.py              # FG movement lists + operational edit
│   │   │   ├── raw_materials.py         # RM entry create + lists (/rm/*)
│   │   │   ├── gate_pass.py             # Gate Pass lifecycle (create/release/dispatch/
│   │   │   │                            # inward/cancel/force-close) + lookups
│   │   │   ├── admin.py                 # User management, dashboard stats (IT Admin)
│   │   │   ├── documents.py             # Mfabric document lookup / consolidation
│   │   │   ├── copacker.py              # Co-packer entries + authenticated image serving
│   │   │   ├── dashboard.py             # RPA / load dashboard API
│   │   │   ├── rpa.py                   # RPA data endpoints
│   │   │   ├── sync.py                  # Manual Mfabric sync trigger + status/logs
│   │   │   └── ping.py                  # Health checks
│   │   │
│   │   ├── schemas/                     # Pydantic request/response models
│   │   │   ├── user_schemas.py          # UserCreate/Response/RoleUpdate, GP location assignment
│   │   │   ├── gate_schemas.py          # Gate entry + operational-edit schemas
│   │   │   ├── gate_pass_schemas.py     # Gate Pass typed request/response (Pydantic v2)
│   │   │   ├── raw_materials_schemas.py
│   │   │   ├── document_schemas.py
│   │   │   ├── filter_schemas.py        # MovementFilters (typed list filters + pagination)
│   │   │   └── token_schemas.py
│   │   │
│   │   ├── services/                    # Business logic (kept out of routers/models)
│   │   │   ├── data_sync_service.py     # Mfabric → document_data sync
│   │   │   ├── db_service.py            # Shared DB helpers
│   │   │   ├── edit_service.py          # 3-colour edit-window logic for InsightsData
│   │   │   └── watsonx_ocr.py           # IBM WatsonX OCR integration
│   │   │
│   │   ├── utils/
│   │   │   ├── roles.py                 # normalize_roles() — single source for role parsing
│   │   │   ├── edit_window.py           # 48-hour edit-window helpers (single source)
│   │   │   ├── errors.py                # Safe error responses (ref-ID + server-side logging)
│   │   │   ├── helpers.py               # Gate-entry number generation, misc helpers
│   │   │   └── security.py              # Role-check helpers
│   │   │
│   │   └── dashboard/etl/               # RPA/load dashboard ETL jobs
│   │
│   ├── tests/                           # pytest suite (SQLite-backed TestClient)
│   │   ├── conftest.py                  # Fixtures: in-memory DB, role-switching client
│   │   ├── test_roles.py                # utils/roles unit tests
│   │   ├── test_edit_window.py          # utils/edit_window unit tests
│   │   ├── test_edit_service.py         # 3-colour edit logic
│   │   ├── test_errors.py               # safe-error / ref-ID behaviour
│   │   ├── test_filter_endpoints.py     # typed filters + GET list endpoints
│   │   ├── test_pagination.py           # skip/limit + total_count
│   │   ├── test_dashboard_stats.py      # aggregated admin stats
│   │   ├── test_gate_pass_flow.py       # Gate Pass lifecycle + access rules
│   │   ├── test_gatepassuser_role.py    # Gate Pass User role + multi-location
│   │   ├── test_security_admin_viewonly.py
│   │   └── test_is_active.py            # account activation / kill switch
│   │
│   ├── scripts/
│   │   ├── init_db.py                   # Fresh install: create DB, load schema, reference data
│   │   ├── seed_sample_data.py          # Fictional demo data for LOCAL testing (--sample-data)
│   │   └── check_db.py, test_ad_connection.py
│   │
│   ├── csv_to_DB.py                     # Mfabric staging → document_data push
│   │                                    # (imported and run by the APScheduler job)
│   ├── pytest.ini                       # Test configuration
│   ├── requirements.txt                 # Python dependencies
│   ├── alembic.ini + migrations/        # Alembic (baseline; see SQL migrations note below)
│   ├── .env.example                     # Backend config template
│   └── .env                             # Backend secrets — NEVER commit
│
├── gate-entry-app/                      # Expo React Native frontend
│   ├── app/                             # Expo Router routes (file-based)
│   │   ├── LoginScreen.js
│   │   ├── index.js                     # Root redirect / auth gate
│   │   ├── landing/                     # Post-login role-based routing
│   │   ├── security/                    # Security dashboard (gate entry + insights tabs)
│   │   │   └── components/              # GateEntryTab, RM tabs, insights, guard gate-pass tab
│   │   ├── gate-pass/                   # Gate Pass module (dashboard, form, list, print)
│   │   ├── admin/ + admin-hub/          # User management + admin hub tiles
│   │   ├── copacker/                    # Co-Packer capture module
│   │   └── rpa/                         # RPA dashboard screens
│   │   │
│   ├── config/navConfig.js              # Role → menu / landing routing config
│   ├── services/api.js                  # Axios client — attaches Bearer token to requests
│   ├── utils/
│   │   ├── jwtUtils.js                  # Token decode + current-user helper + role routing
│   │   ├── storage.js                   # expo-secure-store (mobile) / localStorage (web)
│   │   ├── printGatePass.js             # Printable gate pass (web)
│   │   └── customModal.js               # Cross-platform alert
│   ├── .env.example                     # Frontend config template
│   └── .env                             # Frontend API URL — NEVER commit
│
├── dashboard-web/                       # Separately built static dashboard bundle (RPA/load)
│
├── DB Schemas/                          # Authoritative schema references (per database)
│   ├── schema_bisleri_ecosystem.sql    # CURRENT main DB (consolidate branch, 28 tables +
│   │                                   #   alembic_version stamped at head) — loaded by init_db.py
│   ├── schema_bisleri_01.sql           # SUPERSEDED — old main-branch schema (9 tables), reference only
│   ├── schema_bisleri_dashboard.sql    # Vehicle/load dashboard DB (ETL-defined)
│   └── schema_rpa_automation.sql       # RPA DB reference (externally owned, read-only)
│
├── legacy_sql/                          # Archived pre-Alembic migrations — DO NOT run
│   ├── README.md                       # Why they're archived (effects already applied)
│   ├── schema.sql                      # Old 8-table schema (SUPERSEDED)
│   └── *_migration.sql                 # The hand-written feature migrations
│
└── README.md
```

---

## Modules

**FG Gate Entry** — Log Finished Goods movements (Gate-In / Gate-Out). Searches and validates against Mfabric documents; supports WatsonX OCR for reading document numbers from photos; supports a manual-entry path when ERP data is unavailable.

**RM Gate Entry** — Log Raw Materials vehicle entries with document reference, party, description, and quantity.

**Insights (FG & RM)** — Filterable movement history (date range, vehicle, warehouse, site, movement type), paginated, warehouse-scoped by role. FG insights include the 3-colour operational-edit system within a 48-hour window.

**3-Colour Edit System** — Each FG record surfaces an edit control coloured by state:

| Colour | Meaning |
|---|---|
| Yellow | Inside the 48-hour window, required operational fields (driver, KM, loaders) missing |
| Green | Inside the window, all fields complete |
| Black | 48-hour window expired — view only |

The window and all edit-permission logic are computed server-side (`utils/edit_window.py` + `services/edit_service.py`); the button config the API returns is what the UI renders.

**Gate Pass** — Returnable (R) and Non-Returnable (NR) material passes with a strict lifecycle: `Open → Released → Dispatched`, and for returnable passes `→ [Partially Received →] Inward Received`. Passes are never edited — a wrong pass is cancelled (with a mandatory reason) and recreated. Pass numbers are assigned at submit under a row lock, incremental per (location, type), and never reused. Returnable passes support line-level partial returns (append-only receipt events) and an admin force-close for material that will never return.

**Co-Packer** — Session-based quality capture per co-packer location: product, batch, inspector details, and inline photos. Images are stored on the server filesystem and served through an authenticated endpoint (never as public static files).

**User Management (Admin Hub)** — Assign Access, Register User, and Reset Password screens. Handles roles, warehouse scope, gate-pass location scope, department, and account activation.

**RPA / Load Dashboards** — Analytics served from `dashboard.py` / `rpa.py` and the `dashboard-web/` static bundle.

---

## User Roles & Access Model

Roles are stored as a comma-separated display string in `users_master.role` (e.g. `IT Admin, Security Guard`). A user may hold multiple roles, subject to the combination rules below. Every backend check normalizes roles to lowercase-no-spaces (`itadmin`, `securityguard`, `gatepasscreator`, `gatepassdispatcher`, `copacker`) via `app/utils/roles.py` — never compare `current_user.role` to a literal.

| Role | Capability |
|---|---|
| `Security Guard` | Create/edit FG & RM gate entries (own warehouse, within the 48-hour window). |
| `Gate Pass Dispatcher` | Gate actions on the Gate Pass guard worklist (dispatch / inward) at their assigned location(s). Only assignable together with Security Guard. |
| `Gate Pass Creator` | Create / release / cancel gate passes for their department at their assigned location(s). Cannot be combined with Security Guard or Dispatcher (the creator of a pass can never be the one who dispatches it). May be combined with IT Admin. |
| `IT Admin` | Full administration: user management, dashboards, sync controls, Gate Pass administration. View-only in the gate-entry form. Cannot be combined with Security Guard or Dispatcher. |
| `Co Packer` | Co-Packer capture for their assigned location. Exclusive role — cannot be combined with any other, and requires a `copacker_location`. |

The combination rules are enforced in one place (`validate_role_combo()` in `app/utils/roles.py`) and used by Register User and Assign Access. **`Security Admin`** (re-added 25 Nov 2026) is a standalone, view-only role scoped to one warehouse (Gate Entry, Insights incl. Download Report, and the Gate Pass list); it cannot be combined with any other role; `Gate Pass User` is a retired legacy name (use Creator or Dispatcher).

Two scoping attributes accompany roles: **warehouse** (gate-entry visibility/edit) and **gate-pass location(s)** (Gate Pass visibility/actions). A user can be assigned multiple gate-pass locations via the `user_gate_pass_locations` junction table, exactly one marked as the default.

---

## Authentication & Authorization

- **Login** issues a signed JWT (`sub` = username, plus role and scope claims). Tokens are bearer tokens sent in the `Authorization` header. Lifetime is configurable (`ACCESS_TOKEN_EXPIRE_MINUTES`, default 480 = 8h).
- **Token storage (client):** `expo-secure-store` on Android; browser storage on web (`utils/storage.js` abstracts both).
- **`get_current_user`** (in `app/auth.py`) is the shared dependency for every protected route. It decodes the JWT, loads the user from the database on each request, and enforces the account-activation check — so an account switched off takes effect on the user's next request, not only at next login.
- **Role gates** are applied per router/endpoint using the normalized-role helpers. Access decisions are always server-side; the frontend menu (`config/navConfig.js`) mirrors them for UX only.
- **No-role users** are blocked at login with a clear message and never reach the app shell.

---

## Data Model

Core tables (see `DB Schemas/schema_bisleri_ecosystem.sql` for the authoritative DDL of the current main database):

- **`users_master`** — username (PK), first/last name, `role` (CSV string), `password` (bcrypt hash), `warehouse_code` / `warehouse_name` / `site_code`, `copacker_location`, `department`, `gate_pass_location`, `is_active`, `last_login`.
- **`location_master`** — warehouse code → name / site mappings.
- **`insights_data`** — FG gate-entry log: gate entry no, document type/no, vehicle, warehouse, date/time, movement type, operational fields (driver, KM, loaders), edit tracking. Indexed on `warehouse_code`, `date`, `movement_type` (+ composite).
- **`raw_materials_data`** — RM gate-entry log: gate entry no, gate type, vehicle, document, party, description, quantity, date_time, warehouse/site. Indexed similarly.
- **`document_data`** + **`mfabric_*` staging tables** — consolidated ERP documents and their raw staging feeds.
- **Gate Pass tables** — `gate_pass_headers`, `gate_pass_lines`, `gate_pass_events`, `gate_pass_sequences` (numbering), `gate_pass_parties`, `gate_pass_items`, `gate_pass_cancel_reasons`, `gate_pass_locations`, and `user_gate_pass_locations` (user↔location junction with a default flag).
- **Co-Packer tables** — entries, locations, and session capture (with shift).

---

## API Surface

Route modules and their prefixes (paths below are as seen by FastAPI; Nginx strips the `/api/` prefix before forwarding):

| Router | Prefix / examples |
|---|---|
| `auth.py` | `POST /login`, `POST /logout` |
| `gate.py` | `POST /manual-gate-entry`, `/batch-gate-entry`, `/enhanced-*`, `/multi-document-manual-entry`, `GET /search-recent-documents/{vehicle}` |
| `insights.py` | `GET /movements` (filtered, paginated), `PUT /update-operational-data`, edit statistics |
| `raw_materials.py` | `POST /rm/create-entry`, `GET /rm/entries`, `GET /rm/admin-entries`, `PUT /rm/update-entry` |
| `gate_pass.py` | `GET /gate-pass` (list), `POST /gate-pass`, `POST /gate-pass/{id}/release|cancel|dispatch|inward|force-close`, `GET /gate-pass/{id}`, `GET /gate-pass/my-locations`, lookups (`/locations`, `/departments`, `/parties`, `/items`, `/cancel-reasons`), `GET /gate-pass/guard/pending` |
| `admin.py` | `POST /register`, `PUT /modify-user/{username}`, `PUT /users/{username}/update`, `POST /reset-password`, `GET /list-users`, `GET /search-users`, `GET /admin-dashboard-stats`, `GET /admin-rm-statistics` |
| `documents.py` | Mfabric document lookup / consolidation |
| `copacker.py` | Co-packer entries + `GET /copacker/image/{path}` (authenticated) |
| `sync.py` | `POST /sync/manual`, `GET /sync/status`, `GET /sync/logs` (IT Admin) |
| `dashboard.py` / `rpa.py` | RPA / load analytics |
| `ping.py` | Health checks |

List endpoints accept typed query filters (`from_date`, `to_date`, `warehouse_code`, `site_code`, `vehicle_no`, `movement_type`) and `skip` / `limit` pagination; responses include `count`, `total_count`, `skip`, and `limit`.

---

## Mfabric ERP Sync

Delivery Challan, Invoice, Transfer Order, and RGP records arrive in `mfabric_*` staging tables. `csv_to_DB.py` aggregates them (one row per document) and upserts into the consolidated `document_data` table, which gate entry searches against.

The sync runs on a fixed interval via **APScheduler**, started with the backend in `main.py`, with an initial run on startup. IT Admins can also trigger a manual sync or read sync status/logs through the `/sync/*` endpoints. `csv_to_DB.py` uses a dedicated named logger (`logging.getLogger("csv_to_DB")`, `propagate=False`) so its output is preserved when imported by FastAPI — do not convert it to `logging.basicConfig()`.

### Which tables the 12-hourly copy refreshes

The copy from Bisleri_01 into bisleri_ecosystem (`ecosystem_sync`, at startup and every 12 hours) is switched per table in `bisleri-backend/.env`: `ECOSYSTEM_SYNC_DOCUMENT_DATA`, `ECOSYSTEM_SYNC_INSIGHTS_DATA`, `ECOSYSTEM_SYNC_RAW_MATERIALS_DATA` (all default to `true`). In Production, once the new app is live, set the insights and raw-materials switches to `false`: the new app owns those tables, and the copy would otherwise write the Bisleri_01 version over entries edited within the last 48 hours. Keep `ECOSYSTEM_SYNC_DOCUMENT_DATA=true` while the mfabric feed still lands in Bisleri_01. Restart the backend after changing a switch; the log says which tables were skipped.

### One-off catch-up scripts (`bisleri-backend/app/ecosystem_sync/`)

Run from `bisleri-backend` in the `watsonx` environment. Both default to a **dry run** (report only, nothing changes) and need `--apply` to write. Bisleri_01 is only ever read.

| Command | What it does |
|---|---|
| `python -m app.ecosystem_sync.catchup_documents` | Compares `document_data` row counts per day in Bisleri_01 and bisleri_ecosystem over all history, and (with `--apply`) copies only the days that differ. Fixes documents that reached Bisleri_01 late with an old `document_date`, which the 7-day scheduled sync never sees. `--since YYYY-MM-DD` limits the comparison. |
| `python -m app.ecosystem_sync.sync_last_login` | Copies a newer `last_login` from Bisleri_01 for users who kept using the old app after the user list was copied, so dormant-account reviews are accurate. Only touches `last_login`, only for users that already exist in bisleri_ecosystem, and never moves a date backwards. Users that exist only in Bisleri_01 are listed, not created. |

---

## Prerequisites

Full list with versions, and the `setup.bat` / `start_local.bat` / `start_prod.bat` start-up files: see **[PREREQUISITES.md](PREREQUISITES.md)**.

Install on the host before setup:

| Tool | Minimum version |
|---|---|
| Python | 3.10+ |
| Node.js | 18+ |
| PostgreSQL | 14+ |

---

## Backend Setup

```
cd bisleri-backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Key packages: `fastapi`, `uvicorn`, `sqlalchemy`, `psycopg2-binary`, `pydantic` / `pydantic-settings`, `python-jose[cryptography]`, `passlib[bcrypt]`, `apscheduler`, `python-dotenv`, `alembic`, `email-validator`, `pandas`, `bcrypt`, plus `pytest` + `httpx` for the test suite.

---

## Frontend Setup

```
cd gate-entry-app
npm install --legacy-peer-deps
```

If Expo reports SDK/package version mismatches, run `npx expo install --fix` locally.

---

## Environment Configuration

### Backend — `bisleri-backend/.env`

Copy `.env.example` to `.env` and fill in real values. **Never commit `.env`.**

```env
# Database
DB_USER=postgres
DB_PASSWORD=your_db_password
DB_HOST=localhost
DB_PORT=5432
DB_NAME=bisleri_ecosystem

# JWT — generate with: python -c "import secrets; print(secrets.token_hex(32))"
SECRET_KEY=paste_generated_secret_here
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=480

# Historical / dashboard DB (RPA + load analytics)
HISTORICAL_DB_USER=postgres
HISTORICAL_DB_PASSWORD=your_db_password
HISTORICAL_DB_HOST=localhost
HISTORICAL_DB_PORT=5432
HISTORICAL_DB_NAME=Bisleri_dashboard

# Co-Packer
COPACKER_FEATURE_ENABLED=true
COPACKER_IMAGE_PATH=C:\path\to\copacker_images

# IBM WatsonX OCR
IBM_API_KEY=your_ibm_api_key
IBM_SERVICE_URL=https://eu-de.ml.cloud.ibm.com
IBM_PROJECT_ID=your_ibm_project_id
WATSONX_MODEL=meta-llama/llama-4-maverick-17b-128e-instruct-fp8

# Optional: persistent log file (see Logging section)
FILE_LOGGING=false

# Optional: expose Swagger / API docs. Keep false in production.
ENABLE_DOCS=false
```

| Variable | Description |
|---|---|
| `SECRET_KEY` | Signs all JWTs. Must be a random 32-byte hex string. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Token lifetime in minutes (default 480 = 8h). |
| `COPACKER_IMAGE_PATH` | Absolute server path for co-packer images; created on startup. |
| `IBM_API_KEY` / `IBM_PROJECT_ID` | IBM Cloud credentials for WatsonX OCR. |
| `FILE_LOGGING` | `true` writes a rotating log file; console logging is always on. |
| `ENABLE_DOCS` | `true` exposes `/docs`, `/redoc`, `/openapi.json`; `false` (default) returns 404 for all three. Keep `false` in production; set `true` for local dev. Read once at startup — restart uvicorn after changing. |

### Frontend — `gate-entry-app/.env`

Copy `.env.example` to `.env`. **Never commit `.env`.**

```env
# Production (through Nginx) - set inside build_web.bat (API_URL); the address is fixed into the build
EXPO_PUBLIC_API_URL=https://opshub.bisleri.com:19000/api

# Local development — use your PC's LAN IP, never localhost (tablets can't reach it)
# EXPO_PUBLIC_API_URL=http://192.168.1.XX:8000
```

---

## Database Setup & Migrations

The main database is **`bisleri_ecosystem`** (set `DB_NAME` in `.env`). Schema changes are driven by the SQLAlchemy ORM models and tracked with Alembic (current head: `b8d3f1a6c2e9`; chain `ed3dc61a3e0f` → `b9e4d2a7c1f5` security → `a7c3e5d1f9b2` password policy status → `c4e8a1f7d2b9` inventory).

> **Notes:** the hand-written `*_migration.sql` files that were previously applied by hand are archived in `legacy_sql/` (**do not re-run them**). The old `Bisleri_01` database (main branch, 9 tables) is described by `DB Schemas/schema_bisleri_01.sql`, which is **superseded** and kept for reference only.

### Fresh installation (new machine / local)

`alembic upgrade head` **cannot build an empty database** — the first migrations assume tables that were originally created by hand. Use the init script instead, which loads the full current schema (already stamped at the latest Alembic revision):

```bash
# with bisleri-backend/.env filled in (DB_USER, DB_PASSWORD, DB_HOST, DB_NAME, SECRET_KEY)
python bisleri-backend/scripts/init_db.py                 # DB + schema + reference data
python bisleri-backend/scripts/init_db.py --sample-data   # ... plus fictional demo data
```

It creates the database if missing; loads `DB Schemas/schema_bisleri_ecosystem.sql` only when the database has no tables (an existing database's structure is never touched); and loads the reference data (departments, gate pass locations, cancel reasons). `python setup.py` runs this step for you, and `python setup.py --sample-data` adds the demo data.

### Sample data (local testing only)

`--sample-data` loads fictional warehouses, masters, gate entries, documents, raw-material entries and gate passes covering every status (including one overdue, one partially received and one cancelled), so every screen has something to show. Demo logins — **password `Sample@123`** for all:

| Username | Roles / scope |
|---|---|
| `demo_itadmin` | IT Admin + Gate Pass Creator (IT dept) |
| `demo_creator` | Gate Pass Creator — Mumbai (default), Delhi |
| `demo_guard_mum` | Security Guard — Mumbai |
| `demo_dispatcher` | Security Guard + Gate Pass Dispatcher — Mumbai |
| `demo_guard_del` | Security Guard + Gate Pass Dispatcher — Delhi |
| `demo_inactive` | Deactivated account (shows the "Account deactivated" message) |

Safety guards: the script refuses to load demo data unless `DB_HOST` is `localhost` / `127.0.0.1` / `::1`, and refuses if non-demo users already exist unless `--allow-existing-users` is passed. `--reset` removes the demo data again. **Never run it against UAT or production.**

### Existing databases

Move an existing database forward with `alembic upgrade head` (it applies only the missing revisions).

26 Nov 2026 release — two migrations that can be applied separately:

```bash
cd bisleri-backend
alembic upgrade b9e4d2a7c1f5   # audit trail, users_master.created_at/last_seen_at, Security Settings, alerts
alembic upgrade head           # Blinkit Inventory Portal (item_master columns, blinkit_store_master, warehouse_store_mapping, inventory_*)
python scripts/load_inventory_masters.py --items FG_Item_Master.xlsx --stores Blinkit_Stores.xlsx
python scripts/load_inventory_masters.py --mapping Warehouse_Store_Mapping.xlsx   # Warehouse Code | Store Code (client's Excel)
```

27 Nov 2026: `a7c3e5d1f9b2` (users_master.password_policy_ok / password_changed_at) now sits between the two, and the inventory revision was changed in place (operators are mapped to Blinkit stores: `inventory_operator_stores`). A database that already had the 26 Nov inventory revision: `alembic downgrade b9e4d2a7c1f5`, pull, `alembic upgrade head`, then reload the store master.

30 Nov 2026: revision `d5f9b3c8a2e6` renames the inventory tables for readability (`blinkit_stores` → `blinkit_store_master`, `inventory_batches` → `inventory_submissions`, `inventory_user_warehouses` → `inventory_operator_warehouses`, `inventory_viewer_store` → `inventory_viewer_stores`, `batch_id` → `submission_id`, `batch_no` → `product_batch_no`), drops `inventory_operator_stores` and adds `warehouse_store_mapping` (which warehouse serves which Blinkit store). Operators now get their stores from that mapping; viewers see their store from every warehouse mapped to it. Maintain it in User Management → Warehouse & Stores.

30 Nov 2026: revision `e6a1c4d9b7f3` lets operators correct saved stock lines: `inventory_entries` gets `updated_by`, `updated_at` and `is_active` (false = withdrawn), and the new table `inventory_entry_history` keeps one row per changed field (old value, new value, who, when, reason). Existing lines stay active. `alembic upgrade head` is all that is needed; `alembic downgrade d5f9b3c8a2e6` removes it again.

10 Dec 2026: revision `b8d3f1a6c2e9` drops `inventory_entries.store_code` and adds the index `ix_inventory_entries_date_wh_sku` (date, warehouse, SKU; not unique). The Blinkit store is gone from every Inventory Portal screen, template and export; the tables `blinkit_store_master`, `warehouse_store_mapping` and `inventory_viewer_stores` are kept but unused (the Warehouse & Stores tab in User Management is hidden). Entry is per warehouse: a Bisleri Inventory Operator is assigned one or more warehouses in User Management (`inventory_operator_warehouses`; one = fixed on the entry screen, several = picker of their own), and any operator of a warehouse can edit or withdraw that warehouse's lines (reason required). The date is always today (IST, enforced by the server). Adding the same warehouse + SKU again on the same day saves a new line, the quantities add up, a pop-up shows the saved quantity and the new total before saving, and the audit log gets the sentence "added X to Y already saved today. Total now Z.". Blinkit viewers are not tied to a store: they see one summed row per warehouse, SKU and date (no entry count), the warehouse filter lists warehouses that have an operator unless "Show all warehouses" is on, and a warehouse without data shows a message. History is newest date first, "Cases" is now "Cases/Jars", and both Excel templates have the same six columns (Date, BIPL Warehouse Code, SKU Name, Cases/Jars, Batch, Manufacturing Date), so users must download them again. Run `alembic upgrade head` (downgrade target `f7b2d9c4a1e8`); existing inventory test lines should be cleared first.

9 Dec 2026 (no database change): Bisleri Inventory Operators are no longer assigned warehouses (the table `inventory_operator_warehouses` is kept but ignored). An operator sees every warehouse and picks one per entry, with a toggle between mapped warehouses and all warehouses; stores follow `warehouse_store_mapping`. Operators see all lines but can edit or withdraw only lines they entered. SKUs are shown by name only: the "(MRP …)" bracket and extra spaces are removed, duplicate names are merged into one (the lowest item number is saved), and summaries add items together by name. Excel templates now have a SKU Name column only, so users must download them again.

8 Dec 2026: revision `f7b2d9c4a1e8` adds two optional text columns to `location_master`: `site_type` (Depo / Plant) and `warehouse_type`, as supplied in the new Bisleri Warehouse Master Excel. `alembic upgrade head` is all that is needed; `alembic downgrade e6a1c4d9b7f3` drops them. Load the three masters in one go from `bisleri-backend`: `python scripts/load_inventory_masters.py --warehouses Bisleri_Warehouse_Master.xlsx --stores Blinkit_Store_Master.xlsx --mapping Bisleri_Blinkit_Mapping.xlsx --dry-run` (then again without `--dry-run`). Existing warehouses keep their name and site code; only the two new columns are filled in, and nothing is deleted.

The app runs before either is applied: Security pages say the update is pending and the Inventory Portal answers "not set up yet". `alembic downgrade ed3dc61a3e0f` removes both.

First IT Admin on a brand-new database: `python scripts/init_db.py --create-admin` (command line only, hidden password prompt, refuses if an IT Admin exists).

### Ongoing schema changes (Alembic workflow)

After adding a migration, regenerate `DB Schemas/schema_bisleri_ecosystem.sql` (and its version stamp) so fresh installs stay current.

```bash
# 1. edit the ORM model(s) under app/models/
# 2. autogenerate a migration
alembic revision --autogenerate -m "describe the change"
# 3. review the generated file in migrations/versions/, then apply
alembic upgrade head
```

Helpers: `alembic current` (where a DB is), `alembic history` (revision list), `alembic downgrade -1` (roll back one). The full adoption plan (squash to a clean baseline + the pending `copacker_captures` fix) is documented in `DB_Schema_Alembic_Migration_Plan.pdf`.

### Other databases

`Bisleri_dashboard` (vehicle/load analytics) self-provisions its tables via the ETL code and is **not** managed by Alembic. `RPA_Automation` is owned by external RPA jobs and is read-only to this app. See `DB Schemas/` for reference DDL of both.

---

## Running the App

### Backend

```
cd bisleri-backend
venv\Scripts\activate
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

On startup the backend starts the APScheduler Mfabric sync job and runs an initial sync so document data is fresh before the first request.

### Frontend

```
cd gate-entry-app
npx expo start -c
```

| Platform | How to open |
|---|---|
| Web browser | Press `w` in the Expo terminal |
| Android tablet | Press `a`, or scan the QR code with Expo Go |

Tablets load the JavaScript bundle from the running Expo server, so a reload always fetches the latest client code.

---

## Testing

The backend has a pytest suite under `bisleri-backend/tests/`, run against an in-memory SQLite database with the FastAPI routers mounted and auth/DB dependency-overridden (no Postgres or live JWT required).

```
cd bisleri-backend
pip install pytest httpx          # once per environment (also in requirements.txt)
pytest                            # runs the whole suite
pytest tests/test_gate_pass_flow.py   # a single file
```

The tests double as executable specifications of the business rules (role scoping, the gate-pass lifecycle, the edit window, pagination, and input validation).

---

## Logging & Error Handling

- **Console logging** is always on.
- **Safe errors:** unhandled exceptions return a generic client message with a short reference ID; the full stack trace is written server-side under the same ID (`app/utils/errors.py` + a global handler in `main.py`). Set `DEBUG_ERRORS=true` in `.env` to include raw exception text in responses during local development only.
- **Optional file logging:** set `FILE_LOGGING=true` and restart to also write a rotating log file at `bisleri-backend/logs/app.log` (5 MB per file, 5 backups). The `logs/` directory is gitignored.

---

## Network & Deployment

```
Bisleri Network
      │
      ▼
   Nginx (TLS)
      │
      ├── /api/*  →  FastAPI backend  (127.0.0.1:8000)
      └── /*      →  web app files    (gate-entry-app/dist, made by build_web.bat)
```

Nginx terminates TLS and strips the `/api/` prefix before forwarding to FastAPI — backend routes do not include `/api/`. Since 10 Dec 2026 the production web app is **built once** (`build_web.bat` → `gate-entry-app/dist`) and Nginx serves those plain files for all non-API paths; no Expo / Node process runs on the server. After every `git pull` that changes `gate-entry-app`, run `build_web.bat` (the previous build stays in `dist_previous` for a quick rollback). `build_web.bat` always builds with `--clear`: Expo caches the address it finds, so without it a build could ship an old (for example Development) API address. A ready Nginx site is in `deploy/nginx_opshub.conf.example`.

**CORS (10 Dec 2026):** the browser addresses allowed to call the API are listed in `CORS_ORIGINS` in `bisleri-backend/.env` (exact addresses, comma separated, no wildcard). Production: `CORS_ORIGINS=https://opshub.bisleri.com:19000`. Development: the localhost addresses (also the default when the line is missing). Only the methods GET, POST, PUT, PATCH, DELETE, OPTIONS and the headers Authorization, Content-Type and X-Audit-Reason are allowed.

---

## Supported Devices

| Device | Access |
|---|---|
| Android tablets (gate / plant floor) | Expo Go or a dev/standalone build |
| Windows desktops (office / admin) | Web browser (Chrome recommended) |

iOS is not a target. The app is designed for the Bisleri internal network.

---

## Developer Notes & Conventions

- **Never commit `.env` files.** They hold the DB password, the JWT secret, and IBM credentials. Only `.env.example` belongs in Git.
- **Role checks always normalize.** Use `app/utils/roles.py`; never compare `current_user.role` to a string literal. Roles are CSV display strings; comparisons run on the lowercase-no-space form.
- **The 48-hour edit window is server-enforced.** All window math lives in `app/utils/edit_window.py`; edit permissions in `app/services/edit_service.py`. The frontend renders the button config the API returns — it does not decide edit rights.
- **Access control is server-side.** The frontend menu (`config/navConfig.js`) reflects permissions for UX; the API is the authority. Any new endpoint must apply its own role/scope check via `get_current_user`.
- **Gate passes are immutable.** No edit path exists by design — cancel (with a reason) and recreate. Pass numbers are assigned at submit under a row lock and never reused.
- **List endpoints are typed and paginated.** Filters use the `MovementFilters` schema (unknown fields are rejected); always pass `skip`/`limit` for large result sets.
- **`csv_to_DB.py` is live code**, imported and run by the APScheduler sync job — it is not a throwaway script. Keep its named logger (`propagate=False`); do not switch it to `basicConfig()`.
- **DB changes go through Alembic.** Edit the ORM models, then `alembic revision --autogenerate` and review the result (see [Database Setup & Migrations](#database-setup--migrations)). The old hand-written `*_migration.sql` files are archived in `legacy_sql/` and must not be re-run.
- **Co-packer images are private**, served only via the authenticated `GET /copacker/image/{path}` endpoint with server-side path-traversal protection — never as static files.
- **Run the test suite before committing backend changes:** `pytest` in `bisleri-backend/`.
```
