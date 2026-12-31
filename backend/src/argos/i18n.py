"""The app's language: one for the whole process, chosen in Settings. Both wordings stand
side by side where they are used: `t("저장", "Save")`. Call it while answering, never at
import (tests/test_i18n.py checks): a table built with it would keep its first language."""

from typing import Literal

Language = Literal["ko", "en"]

SETTING = "language"  # app_setting: "ko" | "en"; also the name of its copy in data_dir
_language: Language = "ko"


def t(ko: str, en: str) -> str:
    return en if _language == "en" else ko


def language() -> Language:
    return _language


def set_language(value: Language) -> None:
    global _language
    _language = value
