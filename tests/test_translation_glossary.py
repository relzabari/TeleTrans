import unittest

from tools.translation_glossary import apply_glossary


class TranslationGlossaryTests(unittest.TestCase):
    def test_extra_variants_require_matching_arabic(self):
        for source, before, after in (
            ("عاجل| خبر", "שובר | חדשות", "דחוף | חדשות"),
            ("خبر عاجل| خبر", "שובר | חדשות", "שובר | חדשות"),
            ("اقتحام مخيم بلاطة", "מחנה באלטה", "מחנה בלאטה"),
            ("اقتحام لمخيم بلاطة", "מחנה בלטה", "מחנה בלאטה"),
            ("مخيم آخر", "מחנה באלטה", "מחנה באלטה"),
            ("لمخيم بلاطات", "מחנה באלטה", "מחנה באלטה"),
        ):
            with self.subTest(source=source):
                self.assertEqual(apply_glossary(source, before), after)

    def test_headline_and_place(self):
        self.assertEqual(apply_glossary("عاجل| مخيم بلاطة", "שבירה| מחנה בלטה"),
                         "דחוף | מחנה בלאטה")

    def test_followup(self):
        self.assertEqual(apply_glossary("#متابعة| خبر", "#متابعة| עדכון נוסף"),
                         "עדכון | עדכון נוסף")

    def test_no_unanchored_replacements(self):
        self.assertEqual(apply_glossary("خبر عن بلاطة", "שבירה| מחנה בלטה"),
                         "שבירה| מחנה בלטה")
