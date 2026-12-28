# NexusAI
A production-oriented agentic AI platform integrating large language models, retrieval-augmented generation, intelligent agents and automated workflows.

## Offline agent evaluation

Run the deterministic, cost-free agent regression suite:

```bash
python -m nexusai.agent_evaluation
python -m nexusai.agent_evaluation --json
```

See [agent evaluation and benchmarking](docs/architecture/agent-evaluation.md)
for the synthetic fixture catalogue, report format, limitations and usage.
These checks do not measure live model reasoning quality or provider latency.

## Operational monitoring

The private administrator dashboard includes process-local request, latency,
routing and tool execution metrics. See
[operational metrics](docs/architecture/operational-metrics.md) for access,
privacy boundaries and interpretation.

## Continuous integration

The existing GitHub Actions workflow runs pinned dependency checks, linting,
typing, tests, coverage, offline agent regression, browser tests, wheel
validation and vulnerability auditing. See
[CI quality gates](docs/development/continuous-integration.md) for local checks
and the scope of CI versus private deployment smoke checks.

## Private deployment recovery

Use the [offline backup and restore-verification runbook](docs/deployment/backup-recovery.md)
to capture the stopped application data volume, resume service and test an
isolated temporary reconstruction. The archive contains private data: keep it
on encrypted storage outside the repository. This drill never replaces live data.

## Container security

NexusAI provides hardened container images, SPDX software
inventories, SARIF vulnerability reports and automated
security regression policies.

See [container security and vulnerability management](docs/deployment/container-security.md)
for scanning, baseline review and deployment restrictions.

## Account email lifecycle

The opt-in private backend foundation supports one-time email registration
proof and password recovery for verified ordinary accounts. It is disabled by
default and requires explicit delivery adapter injection. See
[account email lifecycle](docs/architecture/account-email-lifecycle.md)
for the offline tests, migration boundaries and remaining rollout work.


## Private registration controls

The owner-gated pilot supports owner, closed and invitation-only enrollment.
Invitations require the opt-in email lifecycle and active private
administration. See [registration controls](docs/architecture/registration-controls.md)
for mode boundaries, one-time invitation proofs and operator API contracts.
No public registration or live delivery provider is enabled.

## Workspace experience

The private Nexumetria workspace offers distinct Assistant, Knowledge library
and Account usage views, searchable conversations and document-scoped chat
navigation. Completed replies can be exported locally as PDF, Word, Excel, PowerPoint,
RTF, CSV, plain text and Outlook-compatible email files using download controls
or an exact follow-up request. See the [workspace experience](docs/architecture/workspace-experience.md)
for the interaction and privacy boundaries.

## Administration experience

The private Nexumetria administrator interface separates deployment overview,
account management, invitations, operational metrics and audit history into
dedicated views. See the [administration experience](docs/architecture/administration-experience.md)
for data sources, session boundaries and validation.
