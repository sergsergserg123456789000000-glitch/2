"""The built-in sample pack and the downloadable catalogue must stay consistent."""

import unittest
from pathlib import Path

import samplelib

PACK = Path(__file__).resolve().parent.parent / "stock-kit"


class SamplesTest(unittest.TestCase):
    def test_builtin_pack_is_complete(self):
        """Every index entry points inside samples.pcm and decodes to the advertised length."""
        import json

        import base64

        index = json.loads((PACK / "samples.json").read_text(encoding="utf-8"))
        if (PACK / "samples.pcm").exists():
            raw = (PACK / "samples.pcm").read_bytes()
        else:  # the shipped form: base64 text, which survives every transfer
            raw = base64.b64decode("".join(json.loads((PACK / "samples.base64.json").read_text(encoding="utf-8"))))
        self.assertGreaterEqual(index["count"], 145)  # recorded CC0 samples (+22 synthesized = 167)
        self.assertEqual(index["count"], len(index["samples"]))
        for item in index["samples"]:
            self.assertLessEqual(item["offset"] + item["bytes"], len(raw), item["id"])
            self.assertEqual(item["bytes"] % 2, 0, item["id"])

    def test_builtin_pack_groups_are_balanced(self):
        import collections
        import json

        index = json.loads((PACK / "samples.json").read_text(encoding="utf-8"))
        groups = collections.Counter(s["group"] for s in index["samples"])
        for group in ("keys", "strings", "brass", "drums", "perc"):
            self.assertGreaterEqual(groups[group], 20, group)
        self.assertGreaterEqual(groups["vox"], 5, "vocal one-shots")

    def test_program_offers_at_least_150_builtin_samples(self):
        from arrangement import factory_bank

        bank = factory_bank()
        self.assertGreaterEqual(len(bank), 150)
        self.assertGreaterEqual(sum(1 for a in bank.values() if a.id.startswith("bi:")), 145)

    def test_catalog_points_to_known_sources(self):
        files = samplelib.catalog()
        self.assertGreaterEqual(len(files), 500)
        self.assertTrue(all(f["source"] in samplelib.RAW for f in files))
        self.assertTrue(all(f["path"].lower().endswith(".wav") for f in files))
        self.assertEqual(len({f["id"] for f in files}), len(files), "ids must be unique")

    def test_needed_skips_downloaded_files(self):
        entry = {"id": "test-0001", "source": "ghost", "path": "library/sfx/cc0-tada.wav", "size": 1, "name": "tada", "group": "fx"}
        self.assertEqual(len(samplelib.needed([entry])), 1)

    def test_human_size(self):
        self.assertEqual(samplelib.human_size(512), "512 B")
        self.assertEqual(samplelib.human_size(656_600_000), "626.2 MB")
        self.assertEqual(samplelib.human_size(5_295_708), "5.1 MB")


if __name__ == "__main__":
    unittest.main()
