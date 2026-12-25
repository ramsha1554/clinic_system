import re
from typing import Annotated

from pydantic import AfterValidator

_NATIONAL_PATTERN = re.compile(r"^[6-9]\d{9}$")
_SEPARATORS = re.compile(r"[\s\-()]")


def normalize_phone(value: str) -> str:
    cleaned = _SEPARATORS.sub("", value.strip())
    if cleaned.startswith("+91"):
        national = cleaned[3:]
    elif cleaned.startswith("91") and len(cleaned) == 12:
        national = cleaned[2:]
    else:
        national = cleaned
    if not _NATIONAL_PATTERN.fullmatch(national):
        raise ValueError("phone must be a 10-digit Indian mobile number")
    return f"+91{national}"


PhoneNumber = Annotated[str, AfterValidator(normalize_phone)]
