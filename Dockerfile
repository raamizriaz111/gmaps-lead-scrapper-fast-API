# Hugging Face Space (SDK: Docker) running the Gradio app + REST API on port 7860.
# Docker is used instead of the plain Gradio SDK because Playwright's Chromium needs
# system libraries that only root can install (`playwright install --with-deps`).
# Also works on Render (Runtime: Docker), which sets $PORT.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    GRADIO_SERVER_NAME=0.0.0.0

WORKDIR /app

# Playwright's bundled Node driver needs libatomic1, which the slim image lacks.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

# Spaces run the container as user 1000, which must be able to write exports/.
RUN useradd -m -u 1000 user && mkdir -p /app/exports && chown -R user:user /app
USER user
ENV HOME=/home/user

COPY --chown=user:user . .

EXPOSE 7860
CMD ["python", "app.py"]
