"""Decode room IDs from persisted comma lists and legacy request arrays.

Preserve order and duplicates: choosing a coordinator or rejecting duplicate
participants is the caller's policy. Decoding is not identity validation.
"""


def split_csv(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value or "").split(",") if item.strip()]
