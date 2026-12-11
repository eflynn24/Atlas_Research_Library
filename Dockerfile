FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY frontend/ ./frontend/
COPY config/ ./config/
COPY scripts/ ./scripts/
RUN pip install --no-cache-dir .

EXPOSE 8765
CMD ["libgen", "ui", "--host", "0.0.0.0", "--port", "8765", "--root", "/app/data"]
