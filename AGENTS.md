# GIP VISION plugin development

This is an independent React (JavaScript) + Flask application. The platform hosts it inside gVisor. One plugin has one shared SQLite database for every user admitted to the plugin. Publishing another version must preserve that database.

## Commands

- `gipvision-cli dev`: run the local frontend and backend; Ctrl+C stops both.
- `gipvision-cli dev --offline`: use the local example identity without GIP VISION integration.
- `gipvision-cli api:sync`: regenerate the public API operation catalog from the server's OpenAPI schema.
- `gipvision-cli release:simulate`: run frontend and Python tests, build the frontend, exercise migrations on temporary databases, check startup and validate the archive.
- `gipvision-cli export`: create the checked ZIP in `dist/` for browser upload.
- `gipvision-cli publish`: upload a new immutable version without activating it.
- `gipvision-cli deploy`: activate the published version after server checks.
- `gipvision-cli update --version 1.0.1`: publish and deploy an update.
- `gipvision-cli status` / `gipvision-cli logs`: inspect the result.

Never claim that a successful local simulation means a successful server deployment. Check the reported server state separately.

## Structure and local setup

`frontend/` contains React source. `backend/app.py` exports the WSGI `app`. `backend/models.py` contains SQLAlchemy models. `migrations/` and root `alembic.ini` define the Alembic history. `tests/` contains behaviour and upgrade tests. `gipvision.json` declares the package contract, version and public API permissions.

The example is a shared team checklist with a collapsed team-files panel. `notes` keeps the original table and API names for upgrade compatibility; each record contains text, its author, creation time and completion state. React supports adding, inline editing, completion and filtering. Keep the initial screen concise.

The CLI manages `.venv/`, `frontend/node_modules/` and the local database under `.gipvision/data/`. They are development state, never release files. Do not require Docker, a separate database server or manual Gunicorn configuration from the author. Use Python 3.12 and a supported Node.js version.

If Python 3.12 is missing, the CLI downloads its verified private runtime automatically and reuses it across projects. Do not require a manual Python installation or change system Python/PATH. First setup needs internet even with `--offline`; dependency installation stays inside the project. Follow the short setup messages and inspect `.gipvision/logs/setup.log` after a failure. Retrying `dev --offline` preserves project code and SQLite.

## Data and migrations

- The database path is supplied by the platform. Do not store mutable data inside the release directory or derive database names from the current user.
- Only migrations create/alter the schema. Do not call `create_all()` or run migrations during an HTTP request or application import.
- Create a new Alembic revision when models change with `gipvision-cli migration "description"`; review generated operations before accepting them. The command uses the local development database and does not contact the server.
- Published migration files are immutable. Keep one migration head and a connected revision chain. Test upgrades with existing records, not only an empty database.
- SQLite schema changes use Alembic batch operations where needed. Preserve named constraints and check migrated rows.
- Extend `tests/test_app.py` with representative previous-version data for each release. Server deployment separately rehearses the migration on a copy of the actual shared database.
- A failed deployment must not require a destructive downgrade. Fix an activated release by publishing a higher version.

## Plugin files and exports

`backend/files.py` provides `MediaStore`, available as `current_app.extensions["files"]`.
It saves ordinary uploaded files in `media/` beside the database: locally under
`.gipvision/data/`, on the server under `/data/`. Files survive process stops and
version upgrades. They belong to this plugin, not the GIP VISION document storage.
The limit is 10 MiB per file and 512 MiB for all plugin data, including SQLite.
Secure local file handling currently supports macOS and Linux. On Windows the
checklist remains available, while the files panel explains this limitation;
deployed files work on the platform's Linux runtime. Do not replace descriptor-based
path protection with unchecked path joins to work around a local limitation.

The demo accepts one multipart file at `api/files`, lists shared files and serves
binary attachments at `api/files/<id>/download`. Everyone admitted can read;
only the uploader can delete. These business permissions are enforced in Flask
using the current request's `g.current_user`, never the developer's identity.
Adapt and test them if your own application needs more restrictive access.

Use server-generated IDs and the helper's binary handles to process files during
the request. Never join an uploaded filename or request parameter to a disk path.
Names are display metadata; content and metadata are published atomically in
UUID directories. Uploads are streamed with a size limit, failed writes cleaned
up, and symlinks rejected. The helper supports a generated export too:

```python
from io import BytesIO
from flask import current_app, g

files = current_app.extensions["files"]
metadata, source = files.open(file_id)  # Check any additional business ACL first.
with source:
    content = source.read()  # Bounded by the 10 MiB upload limit.
result = files.save(BytesIO(content), "result.bin", g.current_user)
```

Keep file processing bounded by the request time and memory limits. Do not execute
uploaded code, start conversion subprocesses, or introduce workers. Handle invalid
documents as input errors. Use `uploadFile` and `downloadFile` from frontend `api.js`
for multipart and binary data; the existing `request` helper is for JSON. Download
as a Blob attachment with a safe filename, never render uploaded HTML inline.
Do not place `media/` or actual user files in a release ZIP. Do not delete media
during migrations or deployment. `tests/test_files.py` covers persistence, access,
size limits, interrupted writes and path isolation.

## User identity and GIP VISION API

**Default pattern: let Django and the supplied SDK authenticate every request.**
The template already assigns `g.current_user` before each `/api/` handler. Inside
such a handler, use:

```python
from flask import g
from backend.gipvision import call

user = g.current_user
projects = call("v2_gip_vision_v2_projects_list", query={"page_size": "20"})
```

`call(...)` automatically forwards the current request's authorization context;
Django resolves that user and checks their permissions. Do not pass a user ID to
choose whose permissions to use, create another login endpoint or retrieve a
personal credential for application code. In other backend modules, call
`current_user()` inside the request handler instead of reading identity at import.
Keep identity request-local: a process-wide variable, environment setting or
shared SQLite entry cannot represent different concurrent users.

React uses the existing `request('api/context')` helper to read the current user's
profile and integration availability, and `request('api/projects')` to call the
example backend. This endpoint returns profile information, never authorization
material. Use the same application code locally and after deployment; the platform
selects the appropriate request context automatically.

- `gipvision-cli login` authorizes local development and publication only. After deployment, every request uses the person currently signed in to the GIP VISION cabinet, even when another person published or deployed the plugin. Do not copy the developer's login into the application.
- Use `backend.gipvision.current_user()` only within the active request. Never cache one user's identity globally.
- Use `backend.gipvision.call(operation_id, ...)` and `backend/gipvision_operations.json` generated by `api:sync`. Do not invent private API routes or call the GIP VISION database directly.
- The pilot broker transports JSON requests and responses only. Multipart/TUS uploads, binary responses and streaming are not supported, even when those operations appear in the public schema. Do not build a feature that depends on those transports without platform support.
- ERP integration and transcription operations require a persistent integration identity and are outside the plugin profile. The generated plugin catalog excludes them; do not add their routes to the manifest.
- Declare the needed public operations in `gipvision.json`. The platform also checks the current user's project and company permissions.
- Backend requests go through the platform broker. The plugin must not receive the author's publication rights or keep a durable author login.
- Missing or rejected request context must stop the operation. Never fall back to the author, a fixed account or a local broker after a runtime authorization failure. The deployed runtime forces the platform broker even if local development settings were accidentally copied.
- Admission to the plugin does not automatically authorize every record in its own database. Implement and test the business permissions required by the application. Everyone admitted can read the checklist; only a record's author can edit, complete or delete it. Enforce this on the backend, not only through hidden buttons.
- The project list belongs to the current GIP VISION user. Request it on demand and never persist its names or identifiers in the shared checklist database. An offline context disables this integration in the UI, while all local checklist actions remain usable; it is not an authorisation bypass.
- Never include local authorisation, private configuration or actual user databases in source, logs, frontend bundles or release archives.

## Frontend contract

- Production runs in a sandboxed iframe with an opaque origin. Use relative asset and API URLs (`api/notes`, not `/api/notes`). Keep Vite `base: './'`.
- Use `credentials: 'omit'` for fetch. Do not rely on cookies, localStorage, sessionStorage or service workers.
- Do not access the parent window's DOM or session. Current-user information comes from the plugin backend.
- Keep the initial screen concise. Provide visible loading, empty, error and success states; labels and keyboard focus must work.
- Render user strings as text. Do not inject unchecked HTML or use `dangerouslySetInnerHTML` for external data.

## Runtime and release limits

- Only synchronous HTTP request handling is supported. Do not start child processes, background threads, task queues, schedulers, extra listeners or additional services. Celery, RQ, multiprocessing and thread pools are prohibited, including when started by a dependency or migration.
- Browser Worker, SharedWorker, ServiceWorker and worklets are prohibited too. Keep computation on the page or inside a bounded backend request. Do not use PWA plugins that register a service worker.
- The platform owns the single HTTP server and its dependencies. Do not change `backend/dev.py` to launch services: the supplied reloader and Vite are local development tools, never production entrypoints.
- CLI validation runs before setup/build and on the resulting archive; upload repeats validation independently. Static diagnostics are not a sandbox: the server additionally tests startup and enforces the policy throughout execution. A forbidden runtime operation terminates the plugin; catching a Python exception cannot bypass it.
- The platform controls startup, health checks and process limits. `/health` must be fast, read-only and verify that the application's required schema is readable.
- The backend stops after inactivity. Do not implement permanent background loops, schedulers or work that assumes the process stays alive after a response.
- Internet, host files, neighbouring plugins, system services and Docker are unavailable. Use the approved broker for GIP VISION operations.
- Keep requirements exactly pinned with SHA256 hashes for supported wheels in `backend/requirements.lock`. Do not add editable, VCS, URL or source-only dependencies to the first platform profile.
- Versions use exactly `x.y.z`, without leading zeros, suffixes or a leading `v`. Compare components numerically. The server accepts only versions strictly greater than its highest accepted version.
- Before publishing, run `release:simulate`, inspect the package content and test access as at least two users. Never bypass a failing migration or permission check.
