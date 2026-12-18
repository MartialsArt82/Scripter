FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt
COPY --chown=10001:10001 scripter_server ./scripter_server
RUN mkdir -p /var/lib/scripter /backup && chown 10001:10001 /var/lib/scripter /backup
USER 10001:10001
EXPOSE 8081
CMD ["sh", "-c", "umask 077; exec uvicorn scripter_server.app:create_app --factory --host 0.0.0.0 --port 8081 --workers 1 --no-access-log --no-proxy-headers --limit-concurrency 12"]
