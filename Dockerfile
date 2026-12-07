# Optional: container image for hosts that run Docker (Railway, Fly.io, Hugging Face Spaces, a VPS ...).
FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
COPY scripts ./scripts
COPY data/index ./data/index
COPY data/pages ./data/pages
COPY data/pdf_text ./data/pdf_text
RUN useradd --create-home appuser && chown -R appuser /app
USER appuser
ENV PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips=*"]
