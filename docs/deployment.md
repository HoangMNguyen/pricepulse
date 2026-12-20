# Deploy to AWS

[Documentation home](../README.md#documentation) · [Configuration](configuration.md) · [Runbook](RUNBOOK.md)

This guide provisions the repository's `dev` environment. Commands run from the repository
root and create billable resources. Review the Terraform plan before applying it.

## Prerequisites

- AWS credentials for an operator who can provision IAM, plus the AWS CLI.
- A Neon account, organization ID and API key exported as `NEON_API_KEY`.
- An S3 bucket named `pricepulse-tfstate-<account id>` for Terraform state and the account's
  GitHub OIDC provider (`token.actions.githubusercontent.com`). Both are shared account
  resources that this repository reads and never creates; in the reference deployment a
  separate account foundations stack owns them.
- Terraform >=1.10, uv, `psql`, `jq`, and Linux build utilities including `zip`.
- A sender email address and initial recipients for SES verification.

Review [ADR-0006](adr/0006-github-oidc-deploy-role-scope.md): the deploy role is scoped to this
stack's resources and cannot change its own policies or boundary. Configure your own values in
`infra/envs/dev/dev.auto.tfvars`: `neon_org_id`, `ses_sender`, `alert_recipients`, and
`github_repo`. Do not put credentials in that file. Start with `domain_name = null` for the
CloudFront hostname, or use the domain procedure below.

## Initial provisioning

Authenticate with your AWS profile and verify the target account with
`aws sts get-caller-identity`. Then:

```bash
uv sync --locked
TF_STATE_BUCKET="pricepulse-tfstate-$(aws sts get-caller-identity --query Account --output text)"
terraform -chdir=infra/bootstrap init -backend-config="bucket=$TF_STATE_BUCKET"
terraform -chdir=infra/bootstrap plan
terraform -chdir=infra/bootstrap apply
make build
terraform -chdir=infra/envs/dev init -backend-config="bucket=$TF_STATE_BUCKET"
terraform -chdir=infra/envs/dev plan
terraform -chdir=infra/envs/dev apply
scripts/bootstrap_db.sh
```

Bootstrap creates the IAM permissions boundary and keeps its own state in the same bucket
under `bootstrap/`. Environment provisioning creates the application stack. The database
bootstrap must precede migrations so the app roles and their default privileges exist before
the first table does. Confirm the SES identity emails and SNS subscription sent during setup.

```bash
MIGRATE_FUNCTION=$(terraform -chdir=infra/envs/dev output -json function_names | jq -r .migrate)
aws lambda invoke --function-name "$MIGRATE_FUNCTION" \
  --cli-binary-format raw-in-base64-out --cli-read-timeout 330 \
  --payload '{}' /tmp/pricepulse-migration.json
cat /tmp/pricepulse-migration.json
```

Inspect both invocation metadata and the response file: an invocation response alone does not
prove the function succeeded. Stop on `FunctionError` or an error payload; inspect the migrate
logs before running ingestion.

## Verify the deployment

```bash
SCRAPE_FUNCTION=$(terraform -chdir=infra/envs/dev output -json function_names | jq -r .scrape)
aws lambda invoke --function-name "$SCRAPE_FUNCTION" --invocation-type Event \
  --cli-binary-format raw-in-base64-out --payload '{"source":"ikea"}' \
  /tmp/pricepulse-scrape.json
SITE_URL=$(terraform -chdir=infra/envs/dev output -raw site_url)
curl --fail --show-error "$SITE_URL/health"
```

An asynchronous invocation acknowledgement means accepted, not completed. Check scrape/process
logs and `ingestion_run` using the [runbook](RUNBOOK.md#re-run-a-failed-key). Expected results:
a successful ingestion, visible retailer listings, a working `/docs` page, and no Lambda error
payloads.

## Custom domain

1. Set `domain_name` to your hostname. Use `hosted_zone_id` for an existing Route 53 zone;
   otherwise Terraform creates one. Keep `domain_attached = false` initially.
2. Plan and apply. For a newly created zone, obtain `terraform -chdir=infra/envs/dev output name_servers`
   and delegate it through your DNS provider.
3. Check delegation with `dig NS your-hostname`. Set `domain_attached = true`, then plan/apply
   again to validate ACM and attach the hostname to CloudFront.
4. Check HTTPS, the pages' canonical link and `/sitemap.xml` using the resulting `site_url`.

Provider-specific DNS credentials and record IDs belong in private operator notes.

## Email delivery

The only mail is the run digest, sent to `alert_recipients`. SES sandbox delivery requires
each of them, and the sender, to be a verified identity; production access is not needed.
Confirm identity status and inspect rejected messages using the [SES runbook](RUNBOOK.md#ses).
A successful Terraform apply does not establish email deliverability.

## GitHub deployment

Configure repository secrets:

| Secret | Value |
| --- | --- |
| `AWS_DEPLOY_ROLE_ARN` | `terraform -chdir=infra/envs/dev output -raw github_role_arn` |
| `TF_STATE_BUCKET` | The state bucket's name, `pricepulse-tfstate-<account id>` |
| `NEON_API_KEY` | Neon API key |

Configure required reviewers on the GitHub `dev` environment if deployments need a manual gate.
[deploy.yml](../.github/workflows/deploy.yml) runs after successful CI for a push to this
repository's `main`, checks out that commit, builds packages, and publishes a plan summary.
The apply job generates a fresh plan after its environment gate; it does not apply the exact
plan shown by the first job. It then applies, invokes migrations and invalidates CloudFront.

Changes to the boundary, the deploy role, its policies, the OIDC provider or the resources
those policies pin by id require the operator path described in ADR-0006.

## Failed deployment

The workflow applies Terraform before it runs migrations, so new code briefly runs against the
old schema. When a release adds columns the API reads, uncached requests fail until `migrate`
finishes; CloudFront keeps serving cached pages meanwhile.

Identify the failed step before retrying. For Terraform failures, inspect state and a new plan;
for migration failures, inspect the function payload, logs and `alembic_version`. A failed
migration may follow an already-applied application deployment. Prefer a forward repair;
redeploying old code is safe only when it remains compatible with the current schema.
Do not assume an Alembic downgrade is a lossless rollback.

See the runbook for [state locks](RUNBOOK.md#terraform-state-lock),
[database roles](RUNBOOK.md#database) and [deliberate teardown](RUNBOOK.md#tear-down).
