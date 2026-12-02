"""Offline regression tests for project interchange, the time ruler and routing."""

import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

import arrangement as studio
from media import parse_midi


class ArrangementTest(unittest.TestCase):
    def setUp(self):
        self.project = studio.blank_project("Routing Test")
        self.project["master"] = 1
        pcm = np.tile(np.array([0.37, -0.23], dtype=np.float32), (studio.RATE // 2, 1))
        self.asset = studio.Asset("test-source", "Stereo Test", "imports", "WAV", "#f1cf6d", pcm)
        self.assets = {self.asset.id: self.asset}

    def test_tracks_split_left_and_right_in_time(self):
        self.project["clips"] = [studio.new_clip(self.asset, 14, 0.1), studio.new_clip(self.asset, 15, 0.9)]
        plan = studio.MixPlan(self.project, self.assets)
        np.testing.assert_allclose(plan.block(0, 16), 0)
        np.testing.assert_allclose(plan.block(5000, 8), np.tile([0.37, 0], (8, 1)))
        np.testing.assert_allclose(plan.block(43000, 8), np.tile([0, -0.23], (8, 1)))
        self.project["mix"][14]["solo"] = True
        np.testing.assert_allclose(studio.MixPlan(self.project, self.assets).block(43000, 8), 0)

    def test_capture_keeps_output_channels(self):
        self.project["clips"] = [studio.new_clip(self.asset, 14, 0)]
        engine = studio.Player(self.project, self.assets)
        engine.start_capture()
        engine.toggle()
        out = np.zeros((512, 2), np.float32)
        engine.callback(out, 512, None, None)
        np.testing.assert_array_equal(engine.finish_capture(), out)
        self.assertGreater(np.max(out[:, 0]), 0.2)
        self.assertEqual(np.max(out[:, 1]), 0)

    def test_audition_toggle_leaves_transport_running(self):
        self.project["clips"] = [studio.new_clip(self.asset, 14, 0)]
        engine = studio.Player(self.project, self.assets)
        engine.toggle()
        out = np.zeros((512, 2), np.float32)

        self.assertTrue(engine.audition(self.asset))
        engine.callback(out, len(out), None, None)
        self.assertTrue(np.any(out[:, 1]))
        position = engine.frame

        self.assertFalse(engine.audition(self.asset))
        self.assertIsNone(engine.preview_asset)
        engine.callback(out, len(out), None, None)
        np.testing.assert_array_equal(out[:, 1], 0)
        self.assertTrue(np.any(out[:, 0]))
        self.assertTrue(engine.playing)
        self.assertEqual(engine.frame, position + len(out))

        self.assertTrue(engine.audition(self.asset))
        self.assertEqual(engine.preview[1], 0)

    def test_project_embeds_audio_and_exports(self):
        clip = studio.new_clip(self.asset, 0, 0.137)
        clip.update(offset=0.21, length=0.11)
        self.project["clips"] = [clip]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.wham"
            wav = Path(folder) / "mix.wav"
            studio.save_project(path, self.project, self.assets)
            project, bank = studio.load_project(path)
            self.assertEqual(project, self.project)
            np.testing.assert_allclose(bank[self.asset.id].data, self.asset.data, atol=1 / 32767)
            studio.export_mix(wav, project, bank)
            with wave.open(str(wav), "rb") as reader:
                self.assertEqual((reader.getnchannels(), reader.getframerate(), reader.getsampwidth()), (2, 44100, 2))
                self.assertAlmostEqual(reader.getnframes() / studio.RATE, 0.247, places=4)

    def test_audio_backends_are_tried_in_order(self):
        """A device that never produces audio (miniaudio's Null backend) must not be accepted."""
        import types

        player = studio.Player(self.project, self.assets)
        calls = []

        class FakeDevice:
            backend = "Null"

            def start(self, _stream):
                calls.append("miniaudio")

            def close(self):
                calls.append("closed")

        fake = types.SimpleNamespace(PlaybackDevice=lambda **_kw: FakeDevice(),
                                     SampleFormat=types.SimpleNamespace(FLOAT32=0))
        previous = sys.modules.get("miniaudio")
        sys.modules["miniaudio"] = fake
        try:
            with self.assertRaises(RuntimeError):
                player._open_miniaudio(None)
        finally:
            if previous is None:
                sys.modules.pop("miniaudio", None)
            else:
                sys.modules["miniaudio"] = previous
        self.assertEqual(calls, ["miniaudio", "closed"])
        player.close()

    def test_midi_tempo_change_uses_seconds(self):
        body = bytes.fromhex("00ff510307a120 00904564 8360804500 00ff51030f4240 8360904864 8360804800 00ff2f00")
        midi = bytes.fromhex("4d546864000000060000000101e0") + b"MTrk" + len(body).to_bytes(4, "big") + body
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tempo.midi"
            path.write_bytes(midi)
            seconds, _ = parse_midi(path)
            self.assertAlmostEqual(seconds(960), 1.5)
            asset = studio.import_sample(path)
            self.assertEqual(asset.format, "MIDI")
            self.assertAlmostEqual(asset.duration, 2.65, places=3)
            self.assertTrue(np.any(asset.data[int(1.5 * studio.RATE):]))


if __name__ == "__main__":
    unittest.main()