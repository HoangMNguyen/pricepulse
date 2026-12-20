# ADR-0006: GitHub OIDC deploy role scope

Status: recorded decision; amended 2026-11-07 (last section) · Documentation reviewed: 2026-12-19

[Decision index](README.md) · [Current architecture](../architecture.md)

## Context

CI must run `terraform apply`. The alternatives are long-lived IAM user keys stored as GitHub
secrets, or a role assumed through GitHub's OIDC provider. Terraform for this stack touches
~15 AWS services, so a hand-written least-privilege policy is large and brittle; a broad policy
needs a ceiling that the role cannot raise for itself. A role-name prefix alone is a filter, not
a ceiling: a role allowed `iam:*` on `pricepulse-*` can mint a `pricepulse-*` role with any
policy and assume it. And a `workflow_run`-triggered deploy fires for CI runs from pull
requests too, including forks.

## Decision

- `pricepulse-dev-github-deploy` is assumable only via OIDC (`aud = sts.amazonaws.com`) by
  subjects `repo:HoangMNguyen@<id>/pricepulse@<id>:environment:dev` or `...:ref:refs/heads/main`
  (GitHub embeds owner/repo IDs in the subject; the trust policy wildcards only those IDs). It
  carries the AWS-managed `PowerUserAccess` policy. The `deploy` workflow runs in the `dev`
  GitHub environment so a required reviewer can gate applies.
- `infra/bootstrap` (human-applied, local state) owns a managed policy
  `pricepulse-dev-boundary`, the ceiling for every role in the stack: `PowerUserAccess`
  semantics, `iam:CreateServiceLinkedRole`, read of the GitHub OIDC provider, and IAM on
  `pricepulse-*` roles/policies.
- The boundary is self-propagating and self-protecting. `iam:CreateRole`, `PutRolePolicy`,
  `AttachRolePolicy` and `PutRolePermissionsBoundary` are allowed only when the request names the
  boundary itself (`iam:PermissionsBoundary` condition), so a bounded role can only mint bounded
  roles; `iam:DeleteRolePermissionsBoundary` is denied everywhere; every non-read IAM action on
  the boundary policy, the deploy role and the OIDC provider is denied.
- Every role Terraform creates in `infra/envs/dev` — the Lambda roles, the scheduler role and
  the deploy role itself — carries that boundary. The `lambda_function` module requires it.
- The deploy role's inline policy is the same document minus the `PowerUser` ceiling: the
  conditioned grant statement, the enumerated management actions instead of `iam:*`, and the two
  denies. The two documents must stay mirrored; a permission missing from either is denied.
- `deploy.yml` runs only when `ci` succeeded for a `push` to `main` of this repository
  (`workflow_run.event`, `head_repository.full_name`, `head_branch`), configures AWS credentials
  after the build, and exposes `NEON_API_KEY` only to the steps that call Neon or Terraform.

### Bootstrap order

The deploy role cannot attach its own boundary, change its own inline policy, or create the OIDC
provider: those are exactly the actions the denies cover. The order is therefore:

1. `terraform -chdir=infra/bootstrap apply` as a human: state bucket and boundary.
2. `terraform -chdir=infra/envs/dev apply` as a human: OIDC provider, deploy role with boundary
   and inline policy, everything else.
3. CI from then on. Any later change to the deploy role, its inline policy, its tags, the OIDC
   provider or the boundary fails in CI with `AccessDenied` and is applied by a human again.

## Consequences

- No static AWS credentials exist anywhere.
- Creating a `pricepulse-*` role with a policy broader than the boundary yields no more than the
  boundary grants, so the role-name prefix is a real limit.
- The deploy role can still read and write every non-IAM resource in the account: acceptable
  for a personal account dedicated to this project; not acceptable for a shared account. The
  README lists this as the known gap.
- A fork pull request cannot reach the plan job, and a compromised build script does not run
  with AWS credentials in the environment.

## Amendment, 2026-11-07: scoped policies replace `PowerUserAccess`

The text above is the decision as first recorded. Three things changed:

- **The deploy role no longer carries `PowerUserAccess`.** That policy reached every bucket,
  distribution and table in the account, including other projects' resources and Terraform
  state. Two customer-managed policies in `infra/envs/dev/iam_github_deploy.tf` replace it:
  `pricepulse-dev-github-deploy-core` (this environment's state key, the raw bucket's
  configuration, Lambda, log groups, alarms, the alarms topic, SSM parameters, Scheduler, SES
  identities) and `pricepulse-dev-github-deploy-edge` (CloudFront, ACM, the Route 53 zone, the
  HTTP API). Resources are pinned by `pricepulse-dev-*` name, by the `Project=pricepulse` tag
  or by exact id; `*` remains only for actions that have no resource-level permission.
- **The role cannot change its own policies.** `github_iam` and the boundary deny every write
  to `policy/pricepulse-dev-github-deploy-*`, so a change to those policies, or a replacement
  of a resource they pin by id (the CloudFront cache and response headers policies, the HTTP
  API, the hosted zone), is a human apply like the changes listed under "Bootstrap order".
- **Shared account resources moved out.** The Terraform state bucket and the GitHub OIDC
  provider are shared with other projects in the account and now belong to the account
  foundations stack (`HoangMNguyen/hoangmnguyen.com`, `infra/account`), as does the account's
  single cost budget. `infra/bootstrap` owns only the boundary and keeps its state in that
  bucket under `bootstrap/`; this stack reads the OIDC provider by ARN and never creates it.

This narrows the gap recorded under Consequences: outside this stack the role keeps only
actions that have no resource-level permission. Those are list and describe calls, API
Gateway's log-delivery writes including `logs:PutResourcePolicy`, `acm:RequestCertificate`
(conditioned on this stack's hostnames and DNS validation) and `iam:CreateServiceLinkedRole`.
