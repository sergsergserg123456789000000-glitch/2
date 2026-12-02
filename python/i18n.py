"""Interface languages.

Every language is a separate JSON file in ``lang/`` (``en.json``, ``ru.json`` ...). Each file maps a
key such as ``"transport.save"`` to its text, so the program itself contains no translatable text:
it only asks ``tr("transport.save")``. Placeholders in braces are filled by ``tr``:

    tr("status.placed", name="Kick", track=3, seconds=1.5)

The active language is taken from, in order: the ``--lang`` command-line argument, the
``WHAM_LANG`` environment variable, the choice saved in the user settings file, the system locale.
"""

import json
import locale
import os
import sys
from pathlib import Path

LANG_DIR = Path(__file__).resolve().parent / "lang"
FALLBACK = "en"

# Locale -> language file. "C"/"POSIX" and unknown locales fall back to English.
_LOCALE_MAP = {
    "ru": "ru", "be": "be", "uk": "uk", "de": "de", "fr": "fr",
}
_SETTINGS_NAMES = {"win32": "Wham! The Music Box", "darwin": "Wham! The Music Box"}


def settings_dir():
    override = os.environ.get("WHAM_I18N_SETTINGS")  # tests point this at a temp folder
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
        return Path(base) / _SETTINGS_NAMES["win32"]
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / _SETTINGS_NAMES["darwin"]
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "wham-music-box"


def settings_path():
    return settings_dir() / "settings.json"


def load_settings():
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        settings_dir().mkdir(parents=True, exist_ok=True)
        settings_path().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return True
    except OSError:
        return False


def available():
    """[(code, english_name, native_name)] for every language file, English always first."""
    found = []
    for path in sorted(LANG_DIR.glob("*.json")):
        try:
            meta = json.loads(path.read_text(encoding="utf-8")).get("_meta", {})
            code = str(meta.get("code") or path.stem)
            found.append((code, str(meta.get("name") or code), str(meta.get("native") or code)))
        except (OSError, ValueError):
            continue
    codes = [code for code, _n, _native in found]
    return sorted(found, key=lambda entry: (entry[0] != FALLBACK, entry[1])) if FALLBACK in codes else found


def system_language():
    """Language code guessed from the environment (Windows user language, LANG, LC_ALL ...)."""
    candidates = []
    for name in ("WHAM_LANG", "LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        value = os.environ.get(name, "")
        if value and value not in ("C", "C.UTF-8", "POSIX"):
            candidates.append(value)
    try:
        for candidate in (locale.getlocale()[0], locale.getdefaultlocale()[0]):
            if candidate and candidate not in ("C", "POSIX"):
                candidates.append(candidate)
    except ValueError:
        pass
    if sys.platform == "win32":
        for name in ("UK", "BEL"):  # Windows 11+ per-user UI language overrides
            value = os.environ.get(name, "")
            if value and value not in ("C", "C.UTF-8", "POSIX"):
                candidates.append(value)
    for candidate in candidates:
        code = candidate.replace("-", "_").split("_")[0].split(".")[0].lower()
        if code in dict(available() and [(c, c) for c, _n, _native in available()]) or code in _LOCALE_MAP:
            return _LOCALE_MAP.get(code, code)
    return FALLBACK


def normalise(code):
    """Accept 'en_US', 'RU', 'uk-UA', Windows LCIDs like 'ru-RU' and CLI abbreviations."""
    if code is None:
        return None
    text = str(code).strip().replace("-", "_").split("_")[0].split(".")[0].lower()
    return text or None


class Catalogue:
    """Texts of one language with English fallback for missing keys."""

    def __init__(self, code):
        self.code = code if any(c == code for c, _n, _native in available()) else FALLBACK
        self.table = self._read(FALLBACK)
        self.table.update(self._read(self.code))

    @staticmethod
    def _read(code):
        try:
            data = json.loads((LANG_DIR / f"{code}.json").read_text(encoding="utf-8"))
            return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, str)}
        except (OSError, ValueError):
            return {}

    def __call__(self, key, **fields):
        text = self.table.get(key, f"[{key}]")
        if fields:
            try:
                text = text.format(**fields)
            except (KeyError, IndexError, ValueError):
                pass
        return text


class Languages:
    """Loads the catalogue and remembers the language the user picked."""

    def __init__(self, preferred=None):
        self.saved = normalise(preferred) if preferred else None
        self.current = self.saved or normalise(load_settings().get("language")) or system_language()
        self.catalogue = Catalogue(self.current)

    @property
    def code(self):
        return self.catalogue.code

    def select(self, code):
        """Switch to `code`; returns True when the catalogue changed. Not saved automatically.

        The current language and codes without a language file are ignored: a bad value never
        switches the interface to something the user did not ask for."""
        code = normalise(code)
        known = [c for c, _name, _native in available()]
        if not code or code not in known or code == self.catalogue.code:
            return False
        self.catalogue = Catalogue(code)
        self.current = code
        return True

    def remember(self):
        data = load_settings()
        data["language"] = self.catalogue.code
        return save_settings(data)

    def tr(self, key, **fields):
        return self.catalogue(key, **fields)
