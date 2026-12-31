# Docker and PostgreSQL

Dutching uses PostgreSQL 17. Docker Compose runs a dedicated PostgreSQL
container, the scheduled analyzer, and the dashboard. The PostgreSQL data is
stored in the named `postgres_data` volume.

The analyzer runs for today's matches every 30 minutes and analyzes the next
six dates once per day. It saves fetched markets and odds even when no
dutching findings are produced. Historical result backfills fetch match
results only; they cannot recreate historical Norsk Tipping odds.

## Local setup

Requirements: Docker Engine and Docker Compose v2.

1. Copy `.env.example` to `.env`.
2. Set `POSTGRES_PASSWORD` and use the same credentials in `DATABASE_URL`.
   Set API tokens if the analyzer needs to fetch results and odds. `IMAGE_TAG`
   defaults to `latest`; use a `sha-<commit>` tag to pin a specific image.
3. Pull the configured images and start the services:

   ```sh
   docker compose pull
   docker compose up -d
   ```

The dashboard is available at <http://localhost:5001>. PostgreSQL is published
only on loopback at port 5433 by default; change `POSTGRES_PORT` if that port
is already in use. The application containers connect to the Compose service
named `postgres`, not to `localhost`.

Useful commands:

```sh
docker compose logs -f dutching dashboard
docker compose ps
docker compose down
```

`docker compose down` preserves the database volume. `docker compose down -v`
deletes it and all data stored in it.

## Import existing SQLite data

Run the one-time importer before starting the analyzer against the migrated
database. Stop existing writers first and provide each SQLite database that
exists. For example, from the repository directory:

```sh
docker compose up -d postgres
docker compose run --rm -v "${PWD}:/migration" dutching \
  python scripts/migrate_sqlite_to_postgres.py \
  --source /migration/dutching.db \
  --source /migration/poisson_fits.db \
  --backup-dir /migration/sqlite-backups
docker compose up --build -d
```

On PowerShell, run the command on one line:

```powershell
docker compose run --rm --volume "${PWD}:/migration" dutching python scripts/migrate_sqlite_to_postgres.py --source /migration/dutching.db --source /migration/poisson_fits.db --backup-dir /migration/sqlite-backups
```

Omit a `--source` argument for a database file that does not exist. The importer
creates timestamped SQLite backups before importing, refuses to write into
populated PostgreSQL tables, and reports per-table row counts. Keep the
original SQLite files and backups until the import has been checked and the
PostgreSQL backup process is confirmed.

## Run a command

The Compose application image can run a one-off command with the configured
environment and PostgreSQL dependency:

```sh
docker compose run --rm dutching python main.py --help
docker compose run --rm dutching python scripts/init_db.py
```

## Historical result backfill

The backfill first prints a dry-run plan for historical events that have no
saved result. It groups events by the configured provider and skips tournaments
without a provider mapping. Review that output before adding `--execute`, which
fetches results and links matching events. API-Sports requests count toward the
daily quota.

```sh
docker compose run --rm dutching python scripts/backfill_results.py
docker compose run --rm dutching python scripts/backfill_results.py --execute
```

An optional `--date-from YYYY-MM-DD --date-to YYYY-MM-DD` limits the interval.
The command is idempotent and can be rerun after partial provider failures.

## Manual Fotball.no result import

Fotball.no is Norges Fotballforbund's source for Norwegian competitions, not a
comprehensive source for foreign leagues and cups. Download the Excel calendar
for each tournament manually. The importer accepts multiple files, runs in
dry-run mode by default, and links only unresolved events with a matching
tournament name, team names, and kickoff time.

On Windows, mount the download folder read-only into the one-off container,
then pass one `--file` for each tournament:

```powershell
docker compose run --rm -v "C:\Users\stein\Downloads:/imports:ro" dutching `
  python scripts/import_fotball_no_results.py --file /imports/Eliteserien.xlsx
```

Review the dry-run counts before importing:

```powershell
docker compose run --rm -v "C:\Users\stein\Downloads:/imports:ro" dutching `
  python scripts/import_fotball_no_results.py `
  --file /imports/Eliteserien.xlsx --file /imports/NM.xlsx --execute
```

For database tests, start PostgreSQL and provide the test database URL:

```sh
docker compose up -d postgres
docker compose exec postgres createdb -U dutching dutching_test
docker compose run --rm \
  -e DATABASE_URL=postgresql://dutching:change-me-before-running@postgres:5432/dutching_test \
  dutching pytest tests/ -v
```

The test fixtures clear tables in the configured database. Use a disposable
test database, never the application's or a production database.

## Windows Task Scheduler scripts

The legacy PowerShell task scripts use the inherited `DATABASE_URL`,
`FOOTBALL_DATA_TOKEN`, and `API_SPORTS_TOKEN` environment variables; they no
longer contain database paths or API credentials. Configure these variables
outside the repository for the Task Scheduler account. The optional
`backup_db.ps1` workstation task additionally requires `DUTCHING_BACKUP_PATH`
and PostgreSQL 17's `pg_dump` on `PATH`. For Kubernetes deployments, use the
cluster's approved backup system instead.

## Configuration and troubleshooting

- `DATABASE_URL` must be a PostgreSQL connection URL. In Compose, its hostname
  must be `postgres` and its port `5432`.
- The Compose PostgreSQL credentials (`POSTGRES_USER`, `POSTGRES_PASSWORD`,
  and `POSTGRES_DB`) must match the credentials and database in `DATABASE_URL`.
- PostgreSQL readiness can be checked with `docker compose ps` or
  `docker compose logs postgres`.
- The dashboard is exposed on port 5001. Change its host port in
  `docker-compose.yml` if it is already occupied.
- To preserve data, do not use `docker compose down -v`.

## Kubernetes

Kubernetes manifests are in [`k8s/`](./k8s/). Review the storage class,
resource limits, image tag, secret values, and the cluster's PostgreSQL backup
policy before deploying. The manifests create a separate PostgreSQL 17
StatefulSet for Dutching; they do not configure backups or migrate SQLite
files automatically.
