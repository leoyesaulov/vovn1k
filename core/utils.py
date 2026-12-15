"""Общие вспомогательные функции."""
import re

_PK_RE = re.compile(r"[0-9]{1,18}")


def parse_pk(value):
    """
    Идентификатор записи из строки запроса или формы: int или None.

    str.isdigit() пропускает символы вроде «²» и арабско-индийских цифр,
    на которых int() падает с ValueError (ошибка 500), поэтому допускаются
    только ASCII-цифры и не более 18 знаков (укладывается в BIGINT).
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    text = str(value or "").strip()
    return int(text) if _PK_RE.fullmatch(text) else None
