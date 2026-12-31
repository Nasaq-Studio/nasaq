FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.txt
COPY manage.py .
COPY nasaq ./nasaq
COPY desk ./desk
RUN BUILD_STATIC=1 python manage.py collectstatic --noinput
USER 10001:10001
CMD ["gunicorn", "nasaq.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "3", "--no-control-socket"]
