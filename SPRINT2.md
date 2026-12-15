# Sprint 2: shipments and mock payment

The new modules follow the existing Router -> Service -> Repository structure.
Every endpoint reuses Sprint 1 bearer authentication and requires the CUSTOMER
role. A shipment belonging to another customer returns the same 404 as a missing
shipment. The API uses the existing snake_case convention.

## API

| Method | Path | Behavior |
| --- | --- | --- |
| POST | `/api/shipments/estimate` | Quote a shipment without saving it |
| POST | `/api/shipments` | Create a shipment and its initial status log (201) |
| GET | `/api/shipments` | List the current customer's shipments; `offset=0`, `limit=100` (maximum 100) |
| GET | `/api/shipments/my-shipments` | Alias of the current customer's paginated shipment list |
| GET | `/api/shipments/{shipment_id}` | Get an owned shipment with its audit history |
| PATCH | `/api/shipments/{shipment_id}` | Edit allowed fields and append an EDITED audit event |
| POST | `/api/shipments/{shipment_id}/cancel` | Cancel and append CREATED -> CANCELLED history |
| POST | `/api/shipments/{shipment_id}/pay` | Record a mock payment attempt (201) |

Estimate request:

```json
{
  "origin_region": "Dubai",
  "destination_region": "Abu Dhabi",
  "weight_kg": "2.500",
  "shipment_type": "STANDARD"
}
```

Creation uses those fields plus `sender_name`, `sender_phone`, `pickup_address`,
`receiver_name`, `receiver_phone`, and `delivery_address`. PATCH accepts a nonempty
subset of the same fields. Explicit nulls and unknown fields are rejected.
`customer_id`, tracking ID, cost, currency, statuses, and timestamps are assigned
by the server. Weights must be positive, at most 1000 kg, with up to three decimal
places. JSON responses use decimal strings (three places for kg, two for money)
and UTC timestamps.

Creation also accepts the frontend aliases `origin_address` for `pickup_address`,
`dest_address` for `delivery_address`, and `weight` for `weight_kg`. Send one name
per field. Phone numbers and both regions remain required; these support delivery
and server-side pricing. Responses retain the canonical field names, including
`current_status`. Estimate and PATCH requests retain their existing contracts.

Payment body: `{"success": true}` or `{"success": false}`; `{}` defaults to
success. A simulated decline is a successfully recorded FAILED transaction and
therefore also returns 201. The amount and currency always come from the locked,
persisted shipment. No card details or external payment provider are used.

## Frontend integration

`index.html` is a responsive dark glass dashboard with same-page customer login,
a Create Shipment form, and a My Shipments table. It sends bearer-authenticated
JSON to `http://127.0.0.1:8000`, displays the server's tracking
ID and cost, and refreshes the table after creation. The list reads all pages of
the authenticated customer's shipments. API, validation, and network failures
appear in the page; creation failures also display an alert.

Serve the frontend over HTTP from this directory:

```powershell
.\venv\Scripts\python.exe -m http.server 5173 --bind 127.0.0.1
```

Open `http://127.0.0.1:5173/index.html` with the backend running on port 8000.
Sign in on the page with an existing customer account. The login form posts email
and password to `/api/auth/login` and stores the returned JWT in localStorage as
`token`. Existing tokens under `access_token` also work. Sign-out clears both keys
and attempts server-side revocation through `/api/auth/logout`; expired tokens
return the page to the login form. The form's `dest_region` field is sent as
`destination_region` to match the backend. No password is saved in localStorage.
The page includes status badges, empty/error states, horizontally scrollable
shipment history on mobile, and support for reduced motion. All styling, SVG
artwork, and scripts are included in the file with no external dependencies.

Run the frontend interaction checks (Node.js built-ins; no npm install needed):

```powershell
node --test tests/test_frontend_ui.cjs
```

## Record the Sprint 2 demo

With the frontend on port 5173 and the API on port 8000:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -m playwright install chromium
.\venv\Scripts\python.exe demo_recorder_sprint2.py --create-demo-customer
```

The recorder opens headed Chromium with a 1280x720 viewport and video, shows the
UI for two seconds, and tries the supplied superadmin login. Superadmins cannot
create customer shipments. The explicit `--create-demo-customer` option registers
a fresh local customer, then signs in as that customer for the shipment steps.
It creates a real STANDARD shipment from Dubai to Abu Dhabi weighing 5 kg, pauses
2.2 seconds between actions, and verifies the generated tracking ID in the user's
shipment table. Each successful run leaves a customer and shipment in the local
demo database. Existing customer credentials can be supplied through `--email`
and `--password` or the `MOVEXA_DEMO_EMAIL` / `MOVEXA_DEMO_PASSWORD` environment
variables instead.

Native browser alerts are not part of the recorded page viewport. The script
accepts the actual success alert and verifies the page's existing success message
against it, showing that message for three seconds, then the real shipment row
for three seconds. It does not inject confirmation UI, mock API responses, or
modify `index.html`.

Artifacts are saved in `recordings/` beside the script: a timestamped `.webm`,
confirmation/table screenshots, a `.console.log` transcript, and a JSON result
containing the tracking ID, cost, completion status, and network evidence. The
page logs JSON request payloads and server responses. The recorder prints those
browser console messages alongside actual Playwright request/response events,
including HTTP statuses and the allowed CORS origin. It checks that the JWT in
localStorage matches the login response, the shipment request uses that bearer
token, and the history GET returns the new tracking ID. Passwords and JWTs are
redacted from logs without changing the transmitted data.

Failed runs save a `.failed.webm` and an error
screenshot when possible, return a nonzero exit status, and still close the
context to finalize the video. Passwords and tokens are not included in the
result file. Recordings are ignored by Git.

`app/main.py` already enables CORS for the configured origins, methods, and
headers. The defaults permit `http://localhost:5173` and
`http://127.0.0.1:5173`. If `CORS_ORIGINS` is set in `.env` or the environment, it
overrides those defaults; include the actual frontend origin in its comma-separated
value and restart the backend after changing it. Do not open the HTML via `file://`.

## Pricing and lifecycle decisions

The supplied diagrams do not specify rates. `PricingService` accepts an immutable
`Tariff` with these documented demo defaults:

- Same region: AED 20 base; different regions: AED 35 base.
- Add AED 5 per kg, then multiply by 1 for STANDARD or 1.5 for EXPRESS.
- Compare trimmed region names without case sensitivity and round the final cost
  to cents with Decimal ROUND_HALF_UP.

For example, 2.500 kg from Dubai to Abu Dhabi costs AED 47.50 for STANDARD and
AED 71.25 for EXPRESS. Supply an explicit `Tariff` to `PricingService`, or override
the `get_pricing_service` dependency, when business rates are agreed. Creation
calculates the price on the server; changing region, weight, or shipment type
recalculates it during editing. Client prices are rejected.

New shipments start in CREATED with payment_state UNPAID. Only CREATED shipments
can be edited, cancelled, or paid. A successful payment sets payment_state PAID
and freezes editing, while current_status remains CREATED. Cancelling a paid
shipment preserves PAID and its payment history; this sprint has no refund flow.
FAILED attempts leave the shipment unpaid and allow retry. After a SUCCESS,
every further payment attempt returns 409. Existing cancelled or later lifecycle
states also reject edits, cancellation, and payment with 409. Later lifecycle
enum values reserve the domain vocabulary; this sprint exposes no pickup,
transfer, assignment, delivery, or public tracking endpoints.

## Atomicity and conflicts

Shipment creation plus initial log, edits/cancellation plus audit events, and
payments plus payment-state updates each commit in one transaction. Any failure
rolls back all writes. Services require their repositories to share one session.
Updates load a fresh owned row with SELECT FOR UPDATE on PostgreSQL. Optimistic
version checks provide additional protection against stale writes, including on
SQLite; concurrency conflicts return 409.

A database unique constraint protects tracking IDs; creation retries only actual
tracking collisions, at most five times. Payment references are unique. A partial
unique index on payment_transactions.shipment_id WHERE status = 'SUCCESS'
enforces at most one successful payment, including concurrent writers. Other
integrity failures retain their original cause instead of being reported as
tracking or payment duplicates.

## Migration and validation

From the backend directory, with DATABASE_URL and SECRET_KEY configured:

```powershell
.\venv\Scripts\python.exe -m alembic upgrade head
```

Revision `94e2c17ab603` follows Sprint 1 revision `1b7d26c98a40` and creates
`shipments`, `status_logs`, and `payment_transactions` with foreign keys, checks,
indexes, and enum constraints. It does not modify existing user or branch rows.
The downgrade to `1b7d26c98a40` removes these three tables and their Sprint 2 data.
The configured application database is not migrated automatically at startup.

Run checks:

```powershell
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
.\venv\Scripts\python.exe -m ruff check app\modules\shipments app\modules\payments app\core\schemas.py app\main.py tests\conftest.py tests\test_sprint2_*.py alembic\env.py alembic\versions\94e2c17ab603_sprint2_shipments_payments.py
```

Tests use isolated SQLite databases. They cover pricing, validation, policies,
API authorization and ownership, audit creation, collisions and retries,
success/failure/duplicate payments, rollback after partial writes, stale versions,
and migration upgrade/downgrade with existing account preservation. PostgreSQL
constraint translation is tested with driver diagnostics, and PostgreSQL DDL is
checked offline; no live PostgreSQL concurrency test is included.

## File inventory

Created:

- `app/core/schemas.py`: shared UTC and fixed-scale decimal response types.
- `app/modules/shipments/__init__.py`, `models.py`, `schemas.py`, `pricing.py`,
  `policy.py`, `tracking.py`, `exceptions.py`, `repository.py`, `service.py`,
  `deps.py`, `router.py`: shipment domain and application layers.
- `app/modules/payments/__init__.py`, `models.py`, `schemas.py`, `exceptions.py`,
  `repository.py`, `service.py`, `deps.py`, `router.py`: mock payment layers.
- `alembic/versions/94e2c17ab603_sprint2_shipments_payments.py`: reversible schema.
- `tests/test_sprint2_pricing_policy.py`, `tests/test_sprint2_api.py`,
  `tests/test_sprint2_transactions.py`, `tests/test_sprint2_migration.py`: coverage.
- `SPRINT2.md`: API, decisions, migration instructions, and this inventory.

Modified:

- `app/main.py`: register shipment/payment routers and update API metadata.
- `alembic/env.py`: register the new ORM models with Alembic.
- `tests/conftest.py`: register new models in isolated test databases.

No new runtime dependencies are required.
