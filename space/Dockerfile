# fincrime-console: HF Docker Space. Built from the folder scripts/build_space.py stages.
FROM python:3.12-slim

# HF Spaces run the container as UID 1000.
RUN useradd --create-home --uid 1000 user
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user . .
USER user
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

EXPOSE 7860
# One worker: the Kafka consumer thread and the SSE fan-out live in this process.
CMD ["uvicorn", "space.app:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
