FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080 EXPOSURE_DATA=/var/lib/exposure
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir -p /var/lib/exposure
COPY app ./app
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\" --loop uvloop --http httptools --no-access-log --timeout-keep-alive 75 --backlog 2048"]
