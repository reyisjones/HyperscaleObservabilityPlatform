# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| `main` (latest) | ✅ |
| All previous releases | ❌ — please upgrade |

---

## Reporting a Vulnerability

**Please do NOT open a public GitHub issue for security vulnerabilities.**

We take security seriously. If you discover a vulnerability, please report it responsibly using one of the following methods:

### Option 1 – GitHub Private Vulnerability Reporting (preferred)

Use GitHub's built-in private advisory system:
[https://github.com/reyisjones/HyperscaleObservabilityPlatform/security/advisories/new](https://github.com/reyisjones/HyperscaleObservabilityPlatform/security/advisories/new)

### Option 2 – Email

Send a PGP-encrypted email to: **security@your-org.example.com**

Include:
- A description of the vulnerability and its potential impact
- Steps to reproduce (proof-of-concept code if available)
- Affected versions / components
- Any suggested mitigations

---

## Response Timeline

| Stage | Timeline |
|-------|----------|
| Acknowledgement | Within **48 hours** |
| Initial assessment | Within **5 business days** |
| Fix / mitigation plan | Within **30 days** for critical, **90 days** for moderate |
| Public disclosure | Coordinated with reporter after fix is available |

---

## Scope

The following are **in scope** for this project's security policy:

- Remote code execution (RCE)
- Authentication / authorization bypass
- Secret or credential leakage through the API or logs
- Injection vulnerabilities (KQL injection, SSRF, etc.)
- Insecure defaults in the IaC templates that expose sensitive resources
- Supply-chain / dependency vulnerabilities with direct exploitability

The following are **out of scope**:

- Theoretical vulnerabilities without a practical attack path
- Bugs that require physical access to infrastructure
- Social engineering attacks
- Vulnerabilities in third-party dependencies already tracked in Dependabot

---

## Security Best Practices for Contributors

- Never commit secrets, tokens, keys, `.env` files, or certificates
- Use `.env.example` as the only environment template committed to the repo
- All Azure authentication must use **Managed Identity** or **OIDC Workload Identity Federation** — no service principal client secrets in code or CI variables
- Follow least-privilege: scopes granted only as narrow as needed
- Run `pip audit` (or Dependabot) before opening a PR

---

## Hall of Fame

We gratefully acknowledge responsible disclosures. Reporters who follow this policy will be credited here (with permission).
