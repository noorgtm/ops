"""Clean phone numbers before paying to check them."""

import re


def clean(raw, country_code="1"):
    """Return the number as +<country><number>, or None if it can't be a phone number."""
    text = re.sub(r"(?i)\s*(?:ext\.?|extension|x|#)\s*\d+\s*$", "", re.sub(r"\.0+$", "", str(raw or "").strip()))
    if re.search(r"[A-Za-z]", text):
        return None
    digits = re.sub(r"\D", "", text)
    if text.startswith("+"):
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif country_code == "1":
        digits = digits if len(digits) == 11 and digits[0] == "1" else "1" + digits
    elif not (digits.startswith(country_code) and len(digits) > 10):
        # Most countries drop the leading 0 in international format. Italy keeps it.
        digits = country_code + (digits if country_code == "39" else digits.removeprefix("0"))
    if digits.startswith("1"):
        # US and Canada: area code and exchange both start with 2 to 9.
        return "+" + digits if re.fullmatch(r"1[2-9]\d{2}[2-9]\d{6}", digits) else None
    return "+" + digits if re.fullmatch(r"[2-9]\d{7,14}", digits) else None
