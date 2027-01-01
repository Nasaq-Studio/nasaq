FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.txt
# Playwright runs on its own Node, which needs libatomic1 before anything else.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 fonts-noto-core \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*
COPY page.js server.py ./
USER 10001:10001
CMD ["python", "server.py"]
