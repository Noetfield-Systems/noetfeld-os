# Company Agent Runner

Generic, bounded execution service for company-scoped AI work packets.

## Contract

- Receives a task from a control plane using a short-lived GitHub Actions bearer token.
- Restricts execution to the repository configured in TRUSTED_REPOSITORY.
- Reads the workforce contract from COMPANY_WORKFORCE_CONFIG_PATH in the private repository.
- Resolves issue-to-agent ownership from the workforce contract, then enforces the agent's repository path allowlist.
- Creates a branch and draft pull request only.
- Does not merge, deploy, send external messages, move money, or execute production side effects.
- A successful run returns needs_review; verification and release remain separate.

No GitHub personal access token, App private key, model key, or static bearer secret is stored by the service. The short-lived workflow token is passed per request and is not persisted by the service.
