# Continuous integration and quality gates

NexusAI uses one macOS ARM64 Python 3.12 workflow for pushes and pull requests
targeting main, and manual dispatch. It retains the audited platform-specific
hash-verified wheel manifest, constraints, pinned checkout action and read-only
repository permissions. It does not require deployment credentials.

## Quality gates

| Gate | Failure conditions |
| --- | --- |
| Dependencies | Download/hash validation, pinned installation or pip check fails. |
| Engineering | Ruff lint/format, mypy or pytest fails; pytest coverage below the configured 85% threshold. |
| Coverage report | The branch-aware coverage data cannot be generated or summarized. |
| Agent regression | A scripted regression fails, the report is empty, or its offline/zero-paid-call contract is not met. |
| Browser | Any workspace JavaScript syntax check or frontend test fails. |
| Distribution | Offline wheel build fails or its Python/browser files differ from the checkout. Unexpected wheel payload, duplicate entries or invalid ZIP contents also fail the gate. |
| Container security policy | Invalid baseline, expired review, failed policy fixtures or invalid scanner shell syntax. |
| Vulnerability audit | The existing OSV dependency audit reports a vulnerability or cannot complete. |

No separate test run is needed for the coverage report; it uses the existing
pre-commit pytest run. Fixture execution uses the existing offline evaluation
module, not the deployed workspace. Gate outcomes appear in the Actions run
summary; subsequent gates may be skipped after an earlier failure. A skipped
gate is not a pass. The coverage and agent steps report only numeric aggregate
results. Report JSON and the built wheel stay on the ephemeral runner; they
are not uploaded to another service or persisted as downloadable artifacts.

## Local checks

After installing the existing audited development dependencies, use the
following commands from the repository root:

```bash
.venv/bin/python -m ruff check scripts/verify_wheel.py src tests
.venv/bin/python -m ruff format --check scripts/verify_wheel.py src tests
.venv/bin/python -m pre_commit run --all-files --verbose
.venv/bin/python -m nexusai.agent_evaluation
for script in src/nexusai/api/web/*.js; do
    node --check "$script" || exit 1
done
node --test tests/frontend/*.cjs
```

Build one wheel with the installed build backend and no dependency downloads:

```bash
WHEEL_DIR="$(mktemp -d)"
.venv/bin/python -m pip wheel --no-index --no-deps --no-build-isolation \
    --wheel-dir "$WHEEL_DIR" . \
&& .venv/bin/python scripts/verify_wheel.py "$WHEEL_DIR"
```

The validator's unit tests use synthetic ZIP files and do not need a model,
provider key or running Docker service. The wheel directory can be removed
after verification.

## Boundaries

This workflow checks the Python distribution and browser files; it does not
build or deploy a Docker image on the macOS runner. The image requires verified
embedding model files staged outside Git, and private runtime credentials are
not part of CI. Continue to run the Docker smoke checks on the private local
deployment after changes to its runtime. Dependency download and OSV auditing
require network access. All agent evaluation fixtures are offline and scripted.
This workflow adds no runner matrix or paid model calls; the existing runner
still consumes GitHub Actions allowance according to repository settings.

A successful workflow provides evidence about that commit. It does not enforce
a protected branch or prove the application is free of security issues. GitHub
branch protection and required checks are separate repository settings.

## Container security boundary

CI validates the container security policy and its deterministic
regression fixtures. Actual image vulnerability scanning remains
a separate deployment-host requirement.

See [container security](../deployment/container-security.md).
