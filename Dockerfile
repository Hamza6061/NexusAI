# syntax=docker/dockerfile:1
FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /build
RUN python -m venv /opt/venv
RUN /opt/venv/bin/python -m pip install --only-binary=:all: pip==26.3.1 setuptools==84.2.1
ENV PATH="/opt/venv/bin:$PATH"
# The Linux CPU wheel avoids installing CUDA on a CPU-only server.
# Override this version only after testing the complete RAG stack.
ARG TORCH_VERSION=2.14.1
RUN pip install --only-binary=:all: --index-url https://download.pytorch.org/whl/cpu "torch==${TORCH_VERSION}"
COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/
RUN pip install --only-binary=:all: '.[rag]' && pip check
# Ensure no installed runtime dependency requires pip before removing it.
RUN python -c 'from importlib.metadata import distributions; from packaging.requirements import Requirement; required = [d.metadata["Name"] for d in distributions() for raw in (d.requires or []) if (r := Requirement(raw)).name.lower() == "pip" and (r.marker is None or r.marker.evaluate())]; assert not required, required' \
    && python -m pip uninstall --yes pip \
    && python -c 'from importlib.util import find_spec; assert find_spec("pip") is None'

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 nexus \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin nexus \
    && install -d -m 0700 -o nexus -g nexus /app/data
ENV PATH="/opt/venv/bin:$PATH" \
    HOME=/home/nexus \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/tmp/huggingface \
    XDG_CACHE_HOME=/tmp/cache \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false \
    OMP_NUM_THREADS=2 \
    MKL_NUM_THREADS=2
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY configs/embedding-model-lock.json configs/embedding-model-lock.json
COPY deploy/container.py deploy/container.py
COPY models/container-minilm/ /home/nexus/.cache/nexusai/models/all-MiniLM-L6-v2/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/
# Remove redundant global pip and its outdated bundled wheel.
RUN /usr/local/bin/python -m pip --disable-pip-version-check \
    --no-cache-dir uninstall -y pip \
    && rm -f /usr/local/lib/python3.12/ensurepip/_bundled/pip-25.0.1-py3-none-any.whl
USER 10001:10001
RUN python deploy/container.py verify-model \
    && python -c 'from importlib.util import find_spec; assert find_spec("pip") is None' \
    && /usr/local/bin/python -c 'from importlib.util import find_spec; assert find_spec("pip") is None'
EXPOSE 8000
ENTRYPOINT ["python", "/app/deploy/container.py", "run"]
CMD ["python", "-m", "uvicorn", "nexusai.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips=127.0.0.1,172.29.44.2", "--no-access-log"]
