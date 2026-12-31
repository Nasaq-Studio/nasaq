"""Settings for a single-owner, loopback-only deployment."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .secrets import secret

BASE_DIR = Path(__file__).resolve().parent.parent
BUILDING = os.getenv("BUILD_STATIC") == "1"
TESTING = os.getenv("TEST_DB") == "1"
# A missing value means production, so forgetting it never enables subscriptions.
ENVIRONMENT = os.getenv("NASAQ_ENV") or "production"
if ENVIRONMENT not in ("development", "production"):
    raise ImproperlyConfigured("NASAQ_ENV must be development or production.")
# The development compose file sets this. Production has no route to subscriptions.
BRIDGE_URL = os.getenv("NASAQ_BRIDGE", "") if ENVIRONMENT == "development" else ""

SECRET_KEY = "build-only" if BUILDING else secret("django_key")
DEBUG = False
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "desk",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "nasaq.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
WSGI_APPLICATION = "nasaq.wsgi.application"
if not BUILDING:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": "test-db" if TESTING else "db",
            "NAME": "postgres" if TESTING else "nasaq",
            "USER": "postgres" if TESTING else "nasaq",
            "PASSWORD": secret("test_password" if TESTING else "app_password"),
            "OPTIONS": {"connect_timeout": 5},
        }
    }

LOGIN_URL = "login"
AUTHENTICATION_BACKENDS = ["desk.auth.OwnerBackend"]
LOGIN_REDIRECT_URL = "room"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_NAME = "nasaq_session"
CSRF_COOKIE_NAME = "nasaq_csrf"
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_AGE = 8 * 3600
SECURE_REFERRER_POLICY = "same-origin"
LANGUAGE_CODE = "ar"
TIME_ZONE = "Africa/Cairo"
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
