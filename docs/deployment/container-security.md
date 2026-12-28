# Container security and vulnerability management

NexusAI uses hardened application and reverse-proxy images,
pinned base-image digests, restricted runtime permissions,
software inventories and automated vulnerability regression checks.

## Generate security evidence

Build candidate images on the target deployment architecture.

Run the container scanner from the project virtual environment:

    bash deploy/security_scan.sh nexusai:m54-app nexusai:m54-proxy

The scanner produces SPDX inventories, SARIF vulnerability
reports, scanner version information and container image
identities under ~/NexusAI-Security.

Keep these reports outside the Git repository.

## Private regression policy

The security baseline records previously observed critical
and high severity findings, including exact package identities
and review deadlines.

New findings, changed vulnerable package identities, severity
escalations and expired baseline reviews block verification.

A passing regression check does not establish that known
vulnerabilities are harmless or resolved.

## Strict security policy

Run:

    bash deploy/security_scan.sh nexusai:m54-app nexusai:m54-proxy --strict

Strict mode rejects all reported critical and high findings.

Public deployment remains blocked pending remediation,
strict verification and an independent security review.

## Verification requirements

- Scan every new candidate image before deployment.
- Review upstream security updates and unresolved findings.
- Never remove essential operating system packages simply
  to improve vulnerability statistics.
- Verify application functionality after dependency changes.
- Preserve tested rollback images and verified data backups.
- Keep the pilot restricted to localhost during remediation.

## Continuous integration

GitHub Actions validates security policy fixtures, baseline
structure, review deadlines and scanner shell syntax.

It does not build or scan the live deployment images.
Actual container scans must run separately on the deployment
host.

Image identity checks are not signed security attestations.
