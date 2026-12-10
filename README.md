# WattWise

## Deploying to Vercel

Import this repository as a **Django** project. Vercel detects Django from
`manage.py` and loads the WSGI application configured as
`config.wsgi.application`. Do not select Next.js or configure a custom start
command. Enable Vercel system environment variables so the deployment
hostnames are available to Django.

Vercel's default Python runtime is 3.12. The current Gemini SDK supports
Python 3.10 and later. The application makes Gemini requests synchronously
with a 20-second request timeout.

### Environment variables

| Variable | Requirement |
| --- | --- |
| `SECRET_KEY` | Required. Set a unique, securely generated Django secret. |
| `DATABASE_URL` | Required. Set a reachable managed PostgreSQL URL; use the provider's pooled URL for application requests when available. |
| `DEBUG` | Set to `False`. Vercel deployments force debug mode off. |
| `WATTWISE_ELECTRICITY_TARIFF_PER_KWH` | Required for tariff-based estimates; set the applicable commercial tariff in UGX/kWh. |
| `GEMINI_API_KEY` | Optional. Required to enable Gemini analysis. Keep it secret. |
| `GEMINI_MODEL` | Optional. Set the Gemini model when enabling AI analysis. |
| `NOTION_API_KEY` | Required to enable Notion task management. Keep it secret. |
| `NOTION_PROJECTS_DATABASE_ID` | Required. ID of the existing Notion Projects database. |
| `NOTION_TASKS_DATABASE_ID` | Required. ID of the existing Notion Tasks database. |
| `ALLOWED_HOSTS` | Optional comma-separated additional hostnames, such as custom domains. Vercel deployment hostnames are added automatically. |
| `CSRF_TRUSTED_ORIGINS` | Optional comma-separated HTTPS origins for custom domains. Vercel deployment origins are added automatically. |

Vercel's `VERCEL_URL`, `VERCEL_BRANCH_URL`, and
`VERCEL_PROJECT_PRODUCTION_URL` are used for allowed hosts and CSRF origins.
The project keeps the existing project-root `.env` loading workflow for local
development; Vercel environment variables take precedence.

### Static files and database

The existing `STATIC_ROOT` and WhiteNoise manifest storage are supported by
Vercel. Vercel automatically runs `collectstatic` and serves collected assets
from its CDN; no custom build command or static-file service is required.
WhiteNoise remains useful with `vercel dev`.

Vercel Functions have an ephemeral filesystem. Vercel deployments require
`DATABASE_URL` and will fail rather than silently use SQLite. Use an external
managed PostgreSQL service reachable from the Vercel function region. Django
uses short-lived database connections on Vercel; prefer a pooled application
connection URL when the database provider offers one. The local `db.sqlite3`
is not copied to production; transfer any data that must be retained
separately. Use separate databases for Development, Preview, and Production so
preview deployments cannot change production records.

### Notion task management

The staff-only page at `/notion/tasks/` reads the existing `wattwise` project
and its related tasks from the configured databases. It discovers each
database's data source through the Notion API; it does not create projects,
databases, or local Django task tables. Sign in with an existing Django staff
account through `/admin/`. The public energy dashboard remains available as
before.

Share both existing databases with the Notion integration and grant the
content read, insert, and update capabilities needed to view and manage tasks.
The Tasks database must retain its `Project` relation to the Projects database.
Task status and select-assignee choices come from the current Notion schema;
people assignees come from workspace users. If people assignees are used, also
grant the integration user-information capability. Set the three `NOTION_*`
variables in the Vercel Production environment (and local `.env` for local
development). No production migration is required.

### Migrations

Do not run schema migrations in the Vercel build or per-request runtime.
Apply them as a deliberate release step after linking the project and
configuring its production database:

```bash
vercel env run -e production -- python manage.py migrate --noinput
```

Review migration plans and back up production data before applying future
schema changes. The existing `energy` migrations define the current schema.

`build.sh` is retained for the previous Render workflow and is not used by
Vercel. Vercel's native Django runtime loads `config.wsgi.application`
directly; Gunicorn and a Render start command are not needed.
