# Dockerfile — one image, five of the six roles (IMPLEMENTATION_PLAN.md Task 1.7).
#
# The sixth role, render-worker, needs Chromium and is built from the
# separate Dockerfile.playwright (Task 1.8) — bundling Playwright's ~1GB of
# browser dependencies into this image would bloat every other role for a
# capability only one of them uses (ARCHITECTURE.md §5.4's 700MB memory
# note is exactly the cost this split avoids paying everywhere else).
#
# Multi-stage: `builder` has a full toolchain and resolves/installs
# dependencies into a venv; `runtime` copies only that venv onto a slim
# base, so the final image carries no compiler, no build headers, and no
# pip cache.

# ---------------------------------------------------------------------------
# Stage 1: builder
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# build-essential covers any dependency without a prebuilt wheel for this
# platform; it never leaves this stage.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

WORKDIR /build

# Install dependencies before copying application source, so this
# (slow — it resolves the full frozen dependency set) layer is only
# invalidated when pyproject.toml actually changes, not on every code edit.
# setuptools needs the package directory to exist to read metadata, so a
# single stub file is enough at this point.
COPY pyproject.toml README.md ./
RUN mkdir -p ragcrawl && touch ragcrawl/__init__.py
# CPU-only torch wheel, installed before the rest of the dependency set:
# plain PyPI `torch` bundles ~2GB of NVIDIA CUDA libraries (cuBLAS, cuFFT,
# triton, ...) that a GPU-less container (ARCHITECTURE.md's resource
# profiles have no GPU anywhere) never uses. Pre-satisfying `torch` here
# means the later `pip install .` (which pulls it in transitively via
# sentence-transformers) finds it already installed and skips re-resolving
# a CUDA build.
RUN pip install --upgrade pip \
    && pip install torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install .

# Now install the real package (fast: dependencies are already satisfied,
# this only registers the actual source as importable).
COPY ragcrawl ./ragcrawl
RUN pip install --no-deps .

# ---------------------------------------------------------------------------
# Stage 2: runtime
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"

# Non-root, unprivileged application user (Rule: no build toolchain, no
# root process in the final image).
RUN groupadd --system ragcrawl \
    && useradd --system --gid ragcrawl --create-home --home-dir /home/ragcrawl ragcrawl

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=ragcrawl:ragcrawl ragcrawl ./ragcrawl
COPY --chown=ragcrawl:ragcrawl pyproject.toml README.md ./
# Real deployment gap found via Task 11.1's live demo run: config/sites.yaml
# (render recipes, Task 2.12; demo_seeds, Task 11.1) was never copied into
# any image — recipes.py's load_recipes() silently returns "no recipes" on
# a missing file (by design, not a crash), so this had never surfaced as an
# error, just quietly meant zero site-specific render recipes ever applied
# in any deployed container. See docs/DECISIONS.md.
COPY --chown=ragcrawl:ragcrawl config ./config

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

USER ragcrawl

ENTRYPOINT ["/entrypoint.sh"]
