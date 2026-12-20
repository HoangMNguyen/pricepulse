# Runbook

[Documentation home](../README.md#documentation) · [Deployment](deployment.md)

All commands run from the repo root and assume AWS authentication, region `us-east-1`, and
`NEON_API_KEY` exported. Terraform is always addressed with `-chdir=infra/envs/dev`.

```bash
sql() { psql "$(terraform -chdir=infra/envs/dev output -raw migrator_database_url)" -v ON_ERROR_STOP=1 -Atc "$1"; }
```


## Credentials & connections

Use your deployment's AWS profile and export `NEON_API_KEY` before Terraform operations.
Keep operator credentials outside the repository in a file readable only by its owner.
Profile names, account IDs and DNS-provider credentials are deployment-specific.

```bash
aws login --profile "$AWS_PROFILE"
aws sts get-caller-identity
```

Confirm the returned account is the intended deployment before making changes. The SQL helper
above uses the migrator role, which owns every object. GitHub secret setup
and DNS delegation are covered in [deployment](deployment.md).

## Re-run a failed key

Select a key from the query output and replace the example key in the invocation. The synchronous
process call allows time for its 600-second Lambda timeout.

```bash
sql "SELECT id, raw_object_key, status, started_at, error FROM ingestion_run WHERE status = 'failed' OR (status = 'running' AND started_at < now() - INTERVAL '10 minutes') ORDER BY id DESC LIMIT 5"
aws lambda invoke --function-name pricepulse-dev-process --cli-read-timeout 630 --cli-binary-format raw-in-base64-out \
  --payload '{"raw_object_key":"raw/ikea/2026-09-04/130001-abcd1234.json.gz"}' /dev/stdout
```

A `running` row older than `RUN_LEASE_S` (= the function timeout, 600 s) is a worker Lambda
already killed; the re-run reclaims it. Inside the lease the re-run fails with
`RunInProgressError` — wait for the lease, do not force the status. A `succeeded` key is never
reprocessed. To force it: `sql "UPDATE ingestion_run SET status='failed' WHERE raw_object_key='…'"`
first. Re-running an older key after a newer one is safe: chronology follows the payload's
`observed_at`, not the run id. A run that parsed fewer than `MIN_PRODUCTS` products fails before
writing products or observations (`SourceError: ... < MIN_PRODUCTS`): inspect the raw object before retrying.

## Re-run a scrape now

The asynchronous request returns before scraping completes. Follow logs to confirm completion.

```bash
aws lambda invoke --function-name pricepulse-dev-scrape --invocation-type Event --cli-binary-format raw-in-base64-out --payload '{"source":"uniqlo"}' /dev/stdout
aws logs tail /aws/lambda/pricepulse-dev-process --since 10m --follow
```

Expected recovery result: the selected run becomes `succeeded` and current listings remain
correct. Inspect process logs and the SQL status after invocation; an AWS CLI response alone
is not proof of success. If it fails again, retain the error and raw key for diagnosis.

## Query the database

```bash
sql "SELECT version_num FROM alembic_version"
sql "SELECT source_id, count(*) FROM product GROUP BY 1"
sql "SELECT source, name, current_price, reference_price, discount_pct FROM product_price_summary WHERE is_current ORDER BY discount_pct DESC LIMIT 10"
sql "SELECT source, count(*) FILTER (WHERE is_current) AS current, count(*) AS total FROM product_price_summary GROUP BY 1"
```

## Partitions

Created automatically per run; partitions older than `RETENTION_MONTHS` (13) are dropped after each run
by `prune_price_partitions()`, which refuses `keep_months < 1`. By hand:
`sql "SELECT ensure_price_partition('2027-01-01T00:00:00Z')"`, `sql "SELECT prune_price_partitions(13)"`.

A run whose summary refresh or prune failed is marked `failed` (the DML transaction is already
committed); Lambda's automatic retry reclaims it and produces the same alerts. See "Re-run a failed key".

## Leftovers of the removed watch feature

The public price watch was removed ([ADR-0011](adr/0011-read-only-public-site.md)). Nothing
writes `outbox/` or `backup/watch/` in the raw bucket any more; objects written before the
removal expire through the bucket's lifecycle rules (7 and 35 days). Once both prefixes are
empty the `expire-outbox` and `expire-backup` rules in `infra/envs/dev/storage.tf` can go.

```bash
aws s3 ls s3://$(terraform -chdir=infra/envs/dev output -raw raw_bucket)/outbox/ --recursive | tail
aws s3 ls s3://$(terraform -chdir=infra/envs/dev output -raw raw_bucket)/backup/ --recursive | tail
```

## CDN

Pages are cached up to 24 h at CloudFront and invalidated by `notify` after every run. Force it:
`aws cloudfront create-invalidation --distribution-id $(terraform -chdir=infra/envs/dev output -raw cloudfront_distribution_id) --paths '/*'`.
A deploy invalidates `/*`; if a page still looks stale, run the same `aws cloudfront create-invalidation` manually.
Custom domain: `terraform -chdir=infra/envs/dev output name_servers` → registrar; certificate status
`aws acm list-certificates --query 'CertificateSummaryList[].[DomainName,Status]'`.
The response-headers policy carries the CSP: no `'unsafe-inline'`, so a template must never add
inline `<style>`/`<script>`/`on*=` — put it in `src/pricepulse/api/static` instead.

## SES

Sandbox: sender and every recipient must be verified. `aws sesv2 get-email-identity --email-identity you@example.com --query VerificationStatus`.
Re-send verification: `aws sesv2 create-email-identity --email-identity you@example.com` (idempotent).

## Alarms

`pricepulse-dev-alarms` (SNS) receives Lambda error alarms, `no-scrape-<source>` (no scrape in
24 h — the schedule or the scraper is broken), `low-products-<source>` (a run parsed fewer than the
source's `min_products` — the adapter is probably broken), and `on_failure` invocation records from
the asynchronously invoked functions (`scrape`, `process`, `notify`; JSON with
`requestContext.condition` and the error payload). Both metric alarms evaluate one
24-hour period, so a bad datapoint keeps them in `ALARM` for up to a day; skipped (duplicate)
runs emit no `ProductsSeen` datapoint on purpose. Sources, schedules and thresholds come from the
`sources` Terraform variable.

## Database

Neon console → project `pricepulse-dev` shows compute hours, storage and connections. Roles:
`app_migrator` (owner, used by `migrate`), `app_rw` (process), `app_ro` (api, and humans through
`psql`). Rotate an app password:
`terraform -chdir=infra/envs/dev plan -replace=random_password.app_rw -out=rotate.plan` (or
`random_password.app_ro`), review and apply that plan, then run `scripts/bootstrap_db.sh`.
Existing warm processes may retain the old URL; verify fresh connections and recycle affected
functions if necessary.

The API reads as `app_ro`. If uncached pages answer 500 and the `api` log shows
`permission denied for table …` or `… for materialized view …`, the role lacks `SELECT` on that
relation. Grant it as the migrator; tables created later are covered by the default privileges
`scripts/bootstrap_db.sh` sets:

```bash
aws logs tail /aws/lambda/pricepulse-dev-api --since 15m --format short | grep -i "permission denied"
sql "GRANT SELECT ON ALL TABLES IN SCHEMA public TO app_ro"
```

## Terraform state lock

An interrupted `apply` can leave an S3 lock. First confirm no apply is running, including
GitHub Actions. Inspect the lock ID and set `LOCK_ID` to that value before unlocking:

```bash
aws s3 cp s3://$TF_STATE_BUCKET/dev/terraform.tfstate.tflock - | jq -r .ID   # confirm nothing is running first
terraform -chdir=infra/envs/dev force-unlock -force "$LOCK_ID"
```

## Tear down

This is deliberate decommissioning, not deployment recovery. Prerequisites: confirm the AWS
account and Neon project, stop scheduled/deployment activity, and retain required raw payloads
and Terraform state outside resources being deleted.

1. Inspect `infra/envs/dev/database.tf`: `neon_project.main` has `prevent_destroy = true`.
   A normal destroy is blocked. Remove that guard only as part of the reviewed decommissioning
   change when permanent database deletion is intended.
2. Empty the raw bucket only after retaining required data. It has no `force_destroy` setting.
3. Plan destruction, review every resource, then apply the saved plan:

   ```bash
   terraform -chdir=infra/envs/dev plan -destroy -out=destroy.plan
   terraform -chdir=infra/envs/dev apply destroy.plan
   ```

4. Remove the bootstrap stack, which holds only the permissions boundary, after environment
   teardown succeeds: `terraform -chdir=infra/bootstrap destroy`, initialised against the same
   state bucket. The state bucket and the GitHub OIDC provider belong to the account foundations
   stack and are shared with other projects in the account; leave them in place.
5. Remove obsolete DNS delegation at the parent provider. Confirm the intended resources are
   gone and no schedules or CI jobs will recreate them.

If a deletion fails, inspect the remaining resources and state before continuing. Do not remove
state entries merely to hide a failed deletion.
