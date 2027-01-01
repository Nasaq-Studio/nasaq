"""Talk to the browser service. It opens the sites that the owner added."""

import base64

import requests
from django.conf import settings

from nasaq.secrets import secret

CODES = frozenset(
    "no_session site_down site_login site_code site_captcha not_allowed outside changed no_element not_filled not_clicked "
    "form_incomplete unsure invalid_request bad_file gone".split()
)


class BrowserError(Exception):
    """`code` is safe to show and store."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def call(action, mission, **data):
    if not settings.BROWSER_URL:
        raise BrowserError("no_browser")
    sent = False
    try:
        token = secret("browser_token")
        with requests.Session() as session:
            session.trust_env = False
            sent = True
            response = session.post(
                f"{settings.BROWSER_URL}/{action}",
                json={"mission": mission, **data},
                headers={"Authorization": f"Bearer {token}"},
                timeout=(5, 60),
                allow_redirects=False,
            )
        result = response.json()
    except requests.ConnectionError as exc:
        # A dropped connection differs from one that was never made.
        made = not isinstance(
            exc, requests.ConnectTimeout
        ) and "Max retries" not in str(exc)
        raise BrowserError("unsure" if made else "no_browser") from None
    except (requests.RequestException, OSError, RuntimeError, ValueError):
        raise BrowserError("unsure" if sent else "no_browser") from None
    if response.status_code in (401, 404):
        raise BrowserError("no_browser")  # It did not read the request.
    if response.status_code != 200 or not isinstance(result, dict):
        raise BrowserError("unsure")
    if error := result.get("error"):
        raise BrowserError(error if error in CODES else "invalid_request")
    return result


def look(mission):
    result = call("look", mission)
    result["image"] = base64.b64decode(result["image"])
    return result
