FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY notifier.py .
CMD ["sh", "-c", "uvicorn notifier:app --host 0.0.0.0 --port ${NOTIFIER_PORT} --workers 1"]
