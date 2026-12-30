# Kubernetes deployment

The manifests define a dedicated PostgreSQL 17 StatefulSet and services for
Dutching's analyzer and dashboard. They intentionally do not contain database
credentials, persistent-volume policy, resource sizing, or backup
configuration; align those with the cluster's operating standards first.

## Prepare secrets

Create these secrets in the deployment namespace using the cluster's approved
secret-management mechanism:

- `dutching-postgres-auth`: `username` and `password`
- `dutching-app`: `database-url`, and optionally `football-data-token` and
  `api-sports-token`

`database-url` must connect to `dutching-postgres:5432/dutching` and use the
same username and password as `dutching-postgres-auth`. URL-encode special
characters in the credentials. Do not commit secret values or pass them as
literal command-line arguments.

## Deploy and import existing data

1. Review `postgres.yaml` and `app.yaml`; set the cluster's storage class and
   resource requests/limits, and replace the image tag with the immutable tag
   built for the release being deployed.
2. Apply PostgreSQL and wait for it to be ready:

   ```sh
   kubectl apply -f k8s/postgres.yaml
   kubectl rollout status statefulset/dutching-postgres
   ```

3. If importing SQLite data, keep the analyzer deployment stopped. Install
   this project's Python dependencies on an authorized workstation, forward
   the database service in a separate terminal, then run the importer from
   the directory containing the source files:

   ```sh
   kubectl port-forward service/dutching-postgres 5432:5432
   ```

   ```sh
   DATABASE_URL="postgresql://dutching:${POSTGRES_PASSWORD}@localhost:5432/dutching" \
     python scripts/migrate_sqlite_to_postgres.py \
       --source dutching.db \
       --source poisson_fits.db \
       --backup-dir sqlite-backups
   ```

   In PowerShell, set `$env:DATABASE_URL` to the forwarded PostgreSQL URL and
   run `python scripts/migrate_sqlite_to_postgres.py` with the same source
   arguments.

   Omit `--source poisson_fits.db` if that source database does not exist.
   The importer makes timestamped backups, rejects populated destination
   tables, and verifies imported row counts. Keep the SQLite sources and
   backups until the data and PostgreSQL backup/restore procedure are checked.
4. Apply the application manifests:

   ```sh
   kubectl apply -f k8s/app.yaml
   kubectl rollout status deployment/dutching-analyzer
   kubectl rollout status deployment/dutching-dashboard
   ```

For ongoing operation, configure PostgreSQL backups and test restores using
the cluster's established backup system. The manifests do not provide this.
