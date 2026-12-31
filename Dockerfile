FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY static ./static

RUN useradd --create-home snag && chown -R snag /app
USER snag

ENV HOST=0.0.0.0 \
    PYTHONUNBUFFERED=1 \
    SNAG_RESPONSE_LIMIT_MB=4.4

CMD ["python", "app.py"]
