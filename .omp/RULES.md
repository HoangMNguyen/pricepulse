# Persistent requirements

- Never claim tests/checks passed unless actually run; report what was not run.
- Verify repository behavior from source and tests instead of guessing.
- Inspect callers and relevant tests before modifying unfamiliar behavior.
- Prefer the smallest correct change; avoid unrelated refactors.
- Preserve existing interfaces unless the requested change requires otherwise.
- Report unresolved uncertainty explicitly.
- Never weaken or remove tests merely to make changes pass.
- Run infrastructure-mutating Terraform/AWS commands only with explicit user authorization.
- Never commit `.env`, private keys or Terraform state.
