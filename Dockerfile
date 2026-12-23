# syntax=docker/dockerfile:1
# Querion in a container.
#
#   docker build -t querion .
#   docker run -it --rm -v querion:/data querion setup
#   docker run -d --name querion --restart unless-stopped -p 127.0.0.1:8686:8686 -v querion:/data querion
#
# Settings, keys and memory are in /data. For fewer packages, name those you need:
#   docker build --build-arg EXTRAS=slack,mysql -t querion .

ARG PYTHON=3.13

FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:${PYTHON}-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_PROJECT_ENVIRONMENT=/opt/querion
WORKDIR /src
ARG EXTRAS=chat,databases
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project $(printf ' --extra %s' $(echo "$EXTRAS" | tr ',' ' '))
COPY README.md LICENSE ./
COPY querion ./querion
# uv would take an earlier build of querion from its cache when only the code has changed.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --reinstall-package querion $(printf ' --extra %s' $(echo "$EXTRAS" | tr ',' ' '))

FROM python:${PYTHON}-slim-trixie
LABEL org.opencontainers.image.title="Querion" \
      org.opencontainers.image.description="An open source data analyst you can message" \
      org.opencontainers.image.source="https://github.com/anishfyi/querion" \
      org.opencontainers.image.licenses="MIT"
RUN useradd --uid 10001 --home-dir /data --shell /usr/sbin/nologin querion && install -d -o querion -g querion -m 700 /data
COPY --from=build /opt/querion /opt/querion
ENV PATH=/opt/querion/bin:$PATH HOME=/data QUERION_CONFIG=/data/querion.yaml QUERION_HOME=/data QUERION_IMAGE=1 \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
WORKDIR /data
VOLUME /data
EXPOSE 8686
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s \
    CMD ["python", "-c", "import urllib.request as u, sys; sys.exit(u.urlopen('http://127.0.0.1:8686/healthz', timeout=4).read() != b'ok')"]
ENTRYPOINT ["querion"]
CMD ["gateway"]
