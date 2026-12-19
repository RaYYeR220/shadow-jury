# toy stage 1: shared counter. Python standard library only (ruling R-1), so the
# build fetches nothing beyond the base image and the container needs no network at
# run time (R1.8).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv
# Only the service source goes into the image; verify/ stays out (also .dockerignore).
COPY app/ /srv/app/

# The service reads PORT at start-up (default 8080). The image deliberately sets no
# PORT, so `docker run -e PORT=...` is honoured (R1.5).
EXPOSE 8080

# Python as PID 1 has no default SIGTERM handling; SIGINT raises KeyboardInterrupt,
# so `docker stop` ends the server at once instead of after the 10 s kill timeout.
STOPSIGNAL SIGINT

HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os,sys,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8080'), timeout=2); sys.exit(0 if r.status==200 else 1)"]

CMD ["python", "-m", "app.server"]
