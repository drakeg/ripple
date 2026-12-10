# Ripple

[![License](https://img.shields.io/github/license/drakeg/twitclone)](https://github.com/drakeg/twitclone/blob/main/LICENSE)


<!-- madmallard-badges:start -->
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white) ![Flask 3.1.3](https://img.shields.io/badge/Flask-3.1.3-000000?logo=flask&logoColor=white) ![PostgreSQL 18](https://img.shields.io/badge/PostgreSQL-18-4169E1?logo=postgresql&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-supported-2496ED?logo=docker&logoColor=white) ![Docker Compose](https://img.shields.io/badge/Docker_Compose-supported-2496ED?logo=docker&logoColor=white)

![Terraform 1.17.3](https://img.shields.io/badge/Terraform-1.17.3-844FBA?logo=terraform&logoColor=white) ![AWS Provider 6.75.0](https://img.shields.io/badge/AWS_Provider-6.75.0-FF9900?logo=amazonwebservices&logoColor=white) [![CI](https://github.com/drakeg/twitclone/actions/workflows/ci.yml/badge.svg)](https://github.com/drakeg/twitclone/actions/workflows/ci.yml) [![Security policy](https://img.shields.io/badge/Security-policy-blue)](SECURITY.md) [![Issues](https://img.shields.io/github/issues/drakeg/twitclone)](https://github.com/drakeg/twitclone/issues) [![Pull requests](https://img.shields.io/github/issues-pr/drakeg/twitclone)](https://github.com/drakeg/twitclone/pulls)
<!-- madmallard-badges:end -->

Ripple is a Flask-based social networking application inspired by early microblogging platforms. The current application includes user accounts, timelines, follows, posts, reposts, quotes, bookmarks, direct messages, notifications, hashtags, image uploads, scheduled posts, and polls.

> **Project status:** Active development. The numbered product roadmap through Sprint 25 is complete; current work focuses on standards compliance, dependency health, launch-readiness evidence, and selecting the next validated SMB/customer-value priority.
>
> **Naming note:** The product is branded as **Ripple**. The repository and internal Python package remain `twitclone` for now to avoid an unnecessary import and deployment refactor during the branding change.

## Current technology

- Python and Flask
- Flask-SQLAlchemy and Alembic/Flask-Migrate
- Flask-Login and Flask-Bcrypt
- Flask-WTF/CSRF protection
- Gunicorn for WSGI serving
- SQLite for local development and PostgreSQL for production
- APScheduler for scheduled posts
- Pillow for uploaded-image processing

## Local development

### Docker Compose (simplest)

With Docker Desktop or Docker Engine running:

```bash
docker compose up --build
```

Open <http://localhost:8000> on the host running Docker. Compose applies database migrations before its
Gunicorn web service starts, runs scheduled-post processing in a separate
worker, and uses a named volume to preserve the SQLite database and uploaded
media.

By default, Compose publishes Ripple on `0.0.0.0`, so other devices on the same LAN can connect using the Docker host's LAN address, for example `http://192.168.1.50:8000`. Determine the host address with your operating system's normal network tools and use that address instead of `localhost` from another computer. Your host firewall must also allow inbound TCP traffic to the selected Ripple port.

If you intentionally want host-only access, set `RIPPLE_BIND_HOST=127.0.0.1`. Copy `.env.example` to `.env` to configure the Compose deployment without editing YAML:

```bash
cp .env.example .env
docker compose up --build
```

Compose builds the `web`, `worker`, and `migrate` services from the lean
Dockerfile `runtime` target; only the isolated `test` service uses the
`development` target with pytest/dev dependencies.

Compose automatically reads `.env` for interpolation. The example preserves Ripple's durable local defaults (`sqlite:////data/twitclone.db` and `/data/uploads`) while allowing the bind host, published port, scheduler interval, mail settings, media settings, and disabled-by-default Stripe configuration to be changed from the same file.

Ripple also uses a dedicated Docker bridge subnet, defaulting to
`10.254.250.0/24`, so hosts with many Compose projects do not depend on
Docker's finite automatic subnet pool. If that range overlaps a VPN or another
local Docker network, set `RIPPLE_DOCKER_SUBNET` in `.env` to an unused
private subnet.

If port 8000 is already in use by another local application, set a different
host port while leaving Ripple's internal container port unchanged:

```bash
RIPPLE_PORT=8001 docker compose up --build
```

Ripple will then be available at <http://localhost:8001> on the Docker host and at `http://<LAN-IP>:8001` from other systems on the network. This makes it easy to run multiple local applications at the same time without changing Ripple's Gunicorn or health-check ports.

### Demo users and public sample content

For a prospect/demo session, the supported one-command path builds/starts
Compose, waits for readiness, seeds the operator-ready demo, checks the protected
operator route, and prints local/LAN URLs:

```bash
bash scripts/run-pilot-demo.sh
```

For a fresh local installation where Ripple is already running, populate only
the sample content with:

```bash
docker compose exec web flask --app application seed-demo-content
```

The command creates eight demo users, sample posts, hashtags, `@mentions`,
follows, reposts, quotes, and an operator-ready sample Space named **Roadside
Creators Club**. The sample community includes owner/moderator/member roles,
space activity, and one pending moderation appeal so the operator dashboard can
be reviewed immediately. It is idempotent, so running it again does not recreate
the same base content.

Log in as `campfirecode@example.test` to review the owner workflow at
`/spaces/roadside-creators-club/operator`; `bytebloom@example.test` is the
sample moderator. All generated demo accounts use the local-test password
`Passw0rd!`; their email addresses use the reserved `example.test` domain.

The demo seeder is intentionally blocked when `TWITCLONE_ENV=production`. Never
use the shared demo password for real accounts.

After pulling new changes, run the same Compose startup command; startup applies
any new database migrations before serving requests. Stop it with `Ctrl+C`; use
`docker compose down` to stop and `docker compose down -v` only when you
intentionally want to erase local data.

Use `docker compose logs -f worker` to observe scheduled-post processing.
Use `docker compose logs -f web worker` to follow structured application logs.

Compose monitors database readiness at `/health/ready`; `/health/live` provides
a dependency-free liveness signal. See
[`docs/observability.md`](docs/observability.md) for their operational contract.

See [`docs/production-serving.md`](docs/production-serving.md) for the web
process contract and the additional decisions required before public deployment.

Run the complete automated test suite in an isolated one-off container with:

```bash
docker compose run --rm test
```

The test service mounts the current checkout read-only, so this command always
tests current source and test files even when the dependency image is cached.
Rebuild after dependency-file or Dockerfile changes with
`docker compose build test`.

The test service uses an in-memory database and temporary upload directory. It
does not read, migrate, or erase the named volume used by the local application.

### Administrator access

After registering the account normally, promote it by email while Compose is
running:

```bash
docker compose exec web flask --app application make-super-admin user@example.com
```

See [`docs/administration.md`](docs/administration.md) for the non-Docker form,
expected output, production safety notes, and current revocation limitation.

### Prerequisites

- Python 3.12.x
- Git

### Setup

```bash
git clone https://github.com/drakeg/twitclone.git
cd twitclone
python -m venv .venv
```

Activate the virtual environment:

```bash
# Linux/macOS
source .venv/bin/activate

# Windows PowerShell
.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

The production database, durable-media boundary, backup and restore runbook,
rollback procedure, preflight command, and initial cost estimate are documented.
Public deployment still requires provisioning the production resources,
migrating existing media, and completing a successful restore rehearsal.
See [`docs/database.md`](docs/database.md),
[`docs/operations.md`](docs/operations.md), and
[`docs/deployment-costs.md`](docs/deployment-costs.md).
The operations runbook links reusable release-readiness and restore-rehearsal
record templates; completed records must remain in the approved operations
system rather than this repository.

## Agile delivery model

Work is delivered through documented, reviewable increments:

1. A sprint has a clear goal and acceptance criteria.
2. Each sprint uses a dedicated branch and pull request.
3. Code, tests, migrations, configuration, and documentation ship together.
4. Unrelated files are not changed.
5. A sprint is complete only when its acceptance criteria and Definition of Done are met.

See:

- [`docs/PRODUCT_VISION.md`](docs/PRODUCT_VISION.md)
- [`docs/ROADMAP.md`](docs/ROADMAP.md)
- [`docs/AGILE_PROCESS.md`](docs/AGILE_PROCESS.md)
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- [`docs/COMMERCIALIZATION.md`](docs/COMMERCIALIZATION.md)
- [`docs/PILOT_VALIDATION.md`](docs/PILOT_VALIDATION.md)
- [`docs/PILOT_OUTREACH.md`](docs/PILOT_OUTREACH.md)
- [`docs/sprints/SPRINT_0.md`](docs/sprints/SPRINT_0.md)

## Roadmap

The numbered roadmap and sprint records are maintained in
[`docs/ROADMAP.md`](docs/ROADMAP.md) and `docs/sprints/`. Do not use this
README as a second backlog; the roadmap is the source of truth for completed,
active, deferred, and future work.

## Security notice

This repository is currently a development project. Production serving and
recovery contracts and the durable object-storage adapter are defined, but
production resources, media migration, a passing deployment preflight, and a
successful restore rehearsal are still required before public deployment.

## License

No license has been selected yet. Until a license is added, all rights remain with the repository owner.
