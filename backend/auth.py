import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


def validate_init_data(raw, token, max_age=3600):
    """Verify Telegram's HMAC and timestamp before trusting user identity."""
    try:
        pairs = parse_qsl(raw, strict_parsing=True, keep_blank_values=True)
        fields = dict(pairs)
        if len(pairs) != len(fields):
            raise ValueError()
        received = fields.pop("hash")
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(received, expected):
            raise ValueError()
        age = time.time() - int(fields["auth_date"])
        if age < -30 or age > max_age:
            raise ValueError()
        user = json.loads(fields["user"])
        if type(user.get("id")) is not int or user["id"] <= 0 or user.get("is_bot"):
            raise ValueError()
        return user
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Откройте магазин заново через Telegram-бота.") from None
