"""Conservative corrections anchored to the original Arabic."""
import re

HEADLINES = {
    "عاجل": ("דחוף", r"שבירה|שובר|דחוף|מבזק|عاجل"),
    "#متابعة": ("עדכון", r"#?متابعة|#?עדכון|#?מעקב"),
}
PLACES = {
    r"ل?مخيم\s+بلاطة": (r"מחנה\s+(?:בלטה|בלאטה|באלטה)", "מחנה בלאטה"),
}


def apply_glossary(source: str, translated: str) -> str:
    for marker, (replacement, aliases) in HEADLINES.items():
        if re.match(rf"^\s*{re.escape(marker)}\s*\|", source):
            translated = re.sub(rf"^\s*(?:{aliases})\s*\|\s*",
                                f"{replacement} | ", translated, count=1)
    for arabic, (aliases, replacement) in PLACES.items():
        if re.search(rf"(?<!\w){arabic}(?!\w)", source):
            translated = re.sub(rf"(?<!\w){aliases}(?!\w)", replacement, translated)
    return translated
