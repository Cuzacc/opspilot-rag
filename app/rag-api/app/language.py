"""Tiny language detector for the two languages the assistant serves: Vietnamese and English."""

from __future__ import annotations

import re
from typing import Literal

Language = Literal["en", "vi"]

# Letters that only appear in Vietnamese (plus đ). Two or more of them is a reliable signal;
# a single accented letter can come from an English loanword such as "café".
_VIETNAMESE_LETTERS = re.compile(
    r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]",
    re.IGNORECASE,
)


def detect_language(text: str) -> Language:
    return "vi" if len(_VIETNAMESE_LETTERS.findall(text)) >= 2 else "en"
