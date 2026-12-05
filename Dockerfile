# brokerbane: one image, one port, one data volume. Configured by environment variables (see README).
FROM python:3.12-slim AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE NOTICE POLICY.md ./
COPY brokerbane ./brokerbane
COPY web ./web
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim
LABEL org.opencontainers.image.title="brokerbane" \
      org.opencontainers.image.description="Self-hosted data broker removal: an agent, a dashboard and a task runner." \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BROKERBANE_DATA=/data \
    BROKERBANE_HOST=0.0.0.0 \
    BROKERBANE_PORT=8080
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels \
    && groupadd --gid 1000 brokerbane && useradd --uid 1000 --gid 1000 --home-dir /data --no-create-home --shell /usr/sbin/nologin brokerbane \
    && mkdir -p /data && chown brokerbane:brokerbane /data
USER brokerbane
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('BROKERBANE_PORT', '8080') + '/healthz', timeout=4)" || exit 1
ENTRYPOINT ["brokerbane"]
CMD ["serve"]
