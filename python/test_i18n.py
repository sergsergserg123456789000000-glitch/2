"""Language files and the translation keys the desk uses must stay in sync."""

import json
import os
import unittest
from pathlib import Path

import desk  # noqa: E402  (imports pygame: needs a display driver, set below)
import i18n

LANG_DIR = Path(__file__).resolve().parent / "lang"
EXPECTED = ("en", "ru", "de", "fr", "uk", "be")


class I18nTest(unittest.TestCase):
    def test_six_languages_are_shipped(self):
        codes = [code for code, _name, _native in i18n.available()]
        self.assertEqual(sorted(codes), sorted(EXPECTED))
        for code, name, native in i18n.available():
            self.assertTrue(name and native, code)

    def test_every_language_has_the_same_keys(self):
        tables = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in LANG_DIR.glob("*.json")}
        english = {k for k in tables["en"] if not k.startswith("_")}
        for code, table in tables.items():
            self.assertEqual({k for k in table if not k.startswith("_")}, english, code)
            self.assertEqual(table["_meta"]["code"], code)

    def test_placeholders_match_english(self):
        import re

        english = json.loads((LANG_DIR / "en.json").read_text(encoding="utf-8"))
        for path in LANG_DIR.glob("*.json"):
            table = json.loads(path.read_text(encoding="utf-8"))
            for key, text in table.items():
                if key.startswith("_"):
                    continue
                self.assertEqual(sorted(re.findall(r"\{(\w+)\}", text)), sorted(re.findall(r"\{(\w+)\}", english[key])),
                                 f"{path.stem}:{key}")

    def test_desk_uses_only_existing_keys(self):
        """A typo in a key would show up in the UI as '[transport.savs]'."""
        import inspect
        import re

        english = json.loads((LANG_DIR / "en.json").read_text(encoding="utf-8"))
        used = set()
        for name in ("desk.py",):
            source = inspect.getsource(desk)
            used |= set(re.findall(r'self\.tr\("([a-z_.]+)"', source))
            used |= set(re.findall(r'tr\("([a-z_.]+)"', source))
            # tr(f"dialog.help.{n}") style loops
            used |= {f"dialog.help.{n}" for n in range(1, 7)}
        for key in ("group.all", "group.drums", "group.bass", "group.synth", "group.keys", "group.fx", "group.imports",
                    "picker.folder", "picker.import", "picker.load", "picker.save", "picker.export", "picker.sample"):
            used.add(key)
        used |= {k for k in english if k.startswith("error.") or k.startswith("cli.") or k.startswith("status.")
                 or k.startswith("dialog.") or k.startswith("track.") or k.startswith("take.")}
        missing = sorted(k for k in used if k not in english)
        self.assertEqual(missing, [])

    def test_lookup_fills_placeholders_and_falls_back(self):
        russian = i18n.Catalogue("ru")
        self.assertEqual(russian("transport.save"), "СОХРАНИТЬ")
        self.assertEqual(russian("status.placed", name="Kick", track=3, seconds="1.50"),
                         "Kick размещён на дорожке 3 в 1.50 с.")
        self.assertEqual(russian("missing.key"), "[missing.key]")  # unknown key is visible, never silent
        german = i18n.Catalogue("de")
        self.assertEqual(german("track.channel", number=7), "Kanal 7")
        # an unknown language code and a locale-style code both resolve
        self.assertEqual(i18n.Catalogue("xx").code, "en")
        self.assertEqual(i18n.Catalogue("uk_UA").code, "en")  # only plain codes are language files
        self.assertEqual(i18n.Languages("be").code, "be")
        self.assertEqual(i18n.Languages("fr-CA").code, "fr")

    def test_select_switches_and_persists(self):
        """Choosing a language switches the catalogue and is remembered in the settings file."""
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            previous = os.environ.get("WHAM_I18N_SETTINGS")
            os.environ["WHAM_I18N_SETTINGS"] = folder
            try:
                lang = i18n.Languages("en")
                self.assertTrue(lang.select("uk"))
                self.assertEqual(lang.tr("menu.languages"), "МОВА")
                self.assertFalse(lang.select("uk"), "selecting the current language is a no-op")
                self.assertFalse(lang.select("xx"), "unknown codes do not change the catalogue")
                self.assertEqual(lang.code, "uk")
                self.assertTrue(lang.remember())
                self.assertEqual(i18n.load_settings(), {"language": "uk"})
                # a fresh instance starts in the remembered language
                self.assertEqual(i18n.Languages().code, "uk")
            finally:
                if previous is None:
                    os.environ.pop("WHAM_I18N_SETTINGS", None)
                else:
                    os.environ["WHAM_I18N_SETTINGS"] = previous


if __name__ == "__main__":
    unittest.main()
