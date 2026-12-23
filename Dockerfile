# Multi-stage Dockerfile: builder downloads spaCy model into the image,
# runtime stays slim and starts fast.

FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY requirements.txt requirements-gliner.txt ./

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt \
    && /opt/venv/bin/python -m spacy download nl_core_news_lg

# Optioneel: GLiNER, nodig voor /v1/verify. De CPU-index scheelt gigabytes aan CUDA.
ARG WITH_GLINER=false
RUN if [ "$WITH_GLINER" = "true" ]; then \
        /opt/venv/bin/pip install -r requirements-gliner.txt \
            --extra-index-url https://download.pytorch.org/whl/cpu; \
    fi

# ---- Runtime ----
FROM python:3.12-slim AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash --uid 1000 app \
    && mkdir -p /data /home/app/.cache/huggingface \
    && chown -R app:app /data /home/app/.cache

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=app:app app /app/app

USER app
EXPOSE 8000

# 0.0.0.0 is nodig binnen de container. docker-compose.yml bindt de poort aan 127.0.0.1;
# met een kale `docker run -p 8000:8000` staat hij open voor het hele netwerk.

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
