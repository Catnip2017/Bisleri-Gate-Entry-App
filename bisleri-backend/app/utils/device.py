# app/utils/device.py - is the request coming from a mobile phone? (audit point 5, Dec 2026)
#
# Used for the phone-only controls: no Excel/PDF downloads on phones and shorter sessions.
# Tablets and desktop browsers are not phones. The user agent can be faked by a
# determined user, so this is a deterrent backed by download logging, not a hard wall.
import re

PHONE_UA = re.compile(r"Mobi|iPhone|iPod|Android.+Mobile|Windows Phone|BlackBerry|Opera Mini|IEMobile", re.I)
PHONE_DOWNLOAD_MSG = "Downloads are not available on mobile phones. Please use a computer."


def is_phone(request) -> bool:
    try:
        return bool(PHONE_UA.search(request.headers.get("user-agent") or ""))
    except Exception:  # noqa: BLE001
        return False
