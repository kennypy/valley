FROM python:3.12-slim

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg libmagic1 postgresql-client && \
    rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --shell /bin/bash valley
WORKDIR /app

COPY pyproject.toml .
RUN mkdir -p app && touch app/__init__.py && \
    pip install --no-cache-dir . && \
    rm -rf app

COPY . .
RUN find scripts -name '*.sh' -exec sh -c 'tr -d "\r" < "$1" > "$1.tmp" && mv "$1.tmp" "$1" && chmod +x "$1"' _ {} \; && chown -R valley:valley /app

USER valley

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
