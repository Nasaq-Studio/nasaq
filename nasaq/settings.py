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
# The browser opens the practice site only, so it has no use in production.
BROWSER_URL = os.getenv("NASAQ_BROWSER", "") if ENVIRONMENT == "development" else ""

SECRET_KEY = "build-only" if BUILDING else secret("django_key")
DEBUG = False
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
ALLOWED_HOSTS.append("web")  # Idenplane reports sign-outs inside Compose.
HOST = os.getenv("NASAQ_HOST", "") if ENVIRONMENT == "production" else ""
if HOST:
    # Caddy ends HTTPS and sets this header itself, so a visitor cannot send it.
    ALLOWED_HOSTS.append(HOST)
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = 365 * 24 * 3600
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "desk",  # Before the next one, to replace its error page.
    "idenplane.integrations.django",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "nasaq.middleware.same_origin",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "idenplane.integrations.django.middleware.SignInMiddleware",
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
                "desk.auth.account",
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
AUTHENTICATION_BACKENDS = ["desk.auth.IdenplaneOwnerBackend"]
ISSUER = os.getenv("NASAQ_ISSUER", "")
if not ISSUER:
    if not (BUILDING or TESTING):
        raise ImproperlyConfigured("NASAQ_ISSUER must be the address of the realm.")
    ISSUER = "http://localhost/realms/test"
IDENPLANE = {
    "ISSUER": ISSUER,
    "CLIENT_ID": "nasaq-web",
    # Only the web service has this file.
    "CLIENT_SECRET": secret("auth_client", required=False),
    # The development address has no certificate and never leaves this computer.
    "ALLOW_INSECURE_HTTP": ENVIRONMENT == "development",
}
LOGIN_REDIRECT_URL = "room"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_NAME = "nasaq_session"
CSRF_COOKIE_NAME = "nasaq_csrf"
SESSION_COOKIE_SAMESITE = "Lax"  # The browser comes back from Idenplane with it.
CSRF_COOKIE_SAMESITE = "Strict"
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
