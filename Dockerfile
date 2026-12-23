FROM python:3.15.3-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data

# Security updates may be available before the upstream base image is rebuilt.
RUN apt-get update && apt-get upgrade -y --with-new-pkgs --no-install-recommends && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid 10001 --create-home app \
 && mkdir /data && chown app:app /data

WORKDIR /srv
COPY requirements.txt .
# Package installation tools are not required at runtime. Remove them, including
# bundled bootstrap wheels that may contain older vulnerable library versions.
RUN python -m pip install --no-cache-dir -r requirements.txt \
 && python -m pip check \
 && python -m pip uninstall -y setuptools pip \
 && rm -rf "$(python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')/ensurepip"

COPY app ./app
COPY data/content.default.json ./data/content.default.json

USER 10001:10001
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status==200 else 1)"

# Ein Worker mit mehreren Threads: SQLite und das Rate-Limit im Arbeitsspeicher setzen genau einen Prozess voraus.
# Kein Access-Log: Der Zugangs-Token steht im Pfad des Links.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", "--timeout", "30", "--no-control-socket", "app.server:create_app()"]
