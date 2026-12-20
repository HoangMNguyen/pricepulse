# Configuration

[Documentation home](../README.md#documentation) · [Deployment](deployment.md)

Runtime settings are defined in [config.py](../src/pricepulse/config.py). Copy
[.env.example](../.env.example) for local use. Environment variables override `.env`, which
is read relative to the working directory; code defaults apply when neither supplies a value.
Settings are cached per process, so restart local services after changing them.

## Connections and storage

| Variable | Default | Purpose |
| --- | --- | --- |
| `PRICEPULSE_ENV` | `local` | `local`/`test` use pooled DB connections; `dev`/`prod` use `NullPool`. |
| `DATABASE_URL` | Unset | SQLAlchemy URL, including `postgresql+psycopg://`; takes precedence over SSM. |
| `DATABASE_URL_SSM` | Unset | SSM SecureString name containing a SQLAlchemy URL. Terraform uses `/pricepulse/dev/database_url/<role>`. |
| `DB_CONNECT_WAIT_S` | `45` | Retry window for opening the database; dev/prod also set a 10-second connection timeout. |
| `RAW_LOCAL_DIR` | Unset | Directory for raw payloads and delivery markers; example `.env` uses `./data/raw`. |
| `RAW_BUCKET` | Unset | S3 storage bucket; takes precedence over `RAW_LOCAL_DIR`. |
| `AWS_REGION` | `us-east-1` | Region for AWS integrations. |

Configure a database URL or SSM parameter for database work, and a local directory or S3
bucket for storage work. Operator commands that use `DATABASE_URL_SSM` must clear any local
`DATABASE_URL`, including its `.env` value, or the direct URL will win. Terraform's
`migrator_database_url` output is for `psql`; the application needs the `+psycopg` prefix.

## Ingestion and alerts

| Variable | Default | Purpose |
| --- | --- | --- |
| `USER_AGENT` | `pricepulse/0.1` | Retailer HTTP client identification. |
| `RUN_LEASE_S` | `600` | Claim expiry; must match the process Lambda timeout. |
| `MIN_PRODUCTS` | `{}` | JSON mapping of retailer code to minimum parsed products; Terraform supplies deployment floors. |
| `IKEA_ZIP` | Unset | 5-digit ZIP code whose IKEA home-delivery status the scraper records. It is shown on the site. |
| `IKEA_STORES` | Empty list | Comma-separated IKEA store codes (at most 80) whose stock the scraper records; each adds one request per product page to a run (6 on 2026-12-20). |
| `RETENTION_MONTHS` | `13` | Observation partitions retained after ingestion. |
| `ALERT_RECIPIENTS` | Empty list | Comma-separated digest recipients. |
| `ALERT_MIN_DISCOUNT_PCT` | `20` | Threshold, in percent, for new-deal and price-drop alerts. |
| `SES_SENDER` | Unset | Sender identity for actual email delivery. |
| `ALARMS_TOPIC_ARN` | Unset | SNS destination for notification failure reports. |

## API and links

| Variable | Default | Purpose |
| --- | --- | --- |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | Canonical links, `og:url`, `robots.txt` and the sitemap. |
| `CLOUDFRONT_DISTRIBUTION_ID` | Unset | Distribution invalidated by notifications. |

`TEST_DATABASE_URL` belongs to the test harness, not application settings. It defaults to
`postgresql+psycopg://pricepulse:pricepulse@localhost:5433/pricepulse_test` and must name a
`*_test` database. Integration fixtures reset its schema and data.

## Infrastructure inputs

[variables.tf](../infra/envs/dev/variables.tf) defines deployment inputs; [functions.tf](../infra/envs/dev/functions.tf)
wires runtime values into Lambdas. Required inputs include `neon_org_id`, `ses_sender` and
`alert_recipients`. Set `github_repo` to the repository allowed to deploy. Domain configuration
uses `domain_name`, `hosted_zone_id`, `www_alias` and `domain_attached`. `ikea_zip` and
`ikea_stores` become the scrape function's `IKEA_ZIP` and `IKEA_STORES`; leave both unset to
fetch no stock. Store codes are IKEA's own store numbers (211 is Conshohocken, PA), kept as
text because some start with a zero. `dev.auto.tfvars` lists the 62 US stores that answered
on 2026-12-20. The adapter takes a store's name from IKEA's answer, and the `scrape` log warns
about a code IKEA did not answer for.

Keep credentials out of tracked files. Terraform state contains database credentials; protect
the state bucket.
