"""Headless tests for the desk: crisp scaling and Windows-style clip selection."""

import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ["WHAM_WINDOW"] = "2070x1290"  # a 150% display

import pygame as pg  # noqa: E402

import desk  # noqa: E402
from arrangement import blank_project, factory_bank, new_clip  # noqa: E402
from desk import GRID_X, LANES_Y, ROW  # noqa: E402

MODS = {"v": 0}


class DeskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._real_mods = pg.key.get_mods
        pg.key.get_mods = lambda: MODS["v"]

    @classmethod
    def tearDownClass(cls):
        pg.key.get_mods = cls._real_mods
        pg.quit()

    def setUp(self):
        bank = factory_bank()
        project = blank_project("Selection test")
        for track in range(4):
            for start in (1, 3, 5, 7, 9):
                clip = new_clip(bank["stock:kick"], track, start)
                clip["id"] = f"t{track}s{start}"
                project["clips"].append(clip)
        self.app = desk.DeskApp(project, dict(bank), start_audio=False)
        self.app.draw()

    def tearDown(self):
        self.app.player.close()

    # helpers
    def x(self, seconds):
        return GRID_X + seconds * self.app.scale - self.app.scroll

    @staticmethod
    def y(track):
        return LANES_Y + track * ROW + ROW / 2

    def point(self, cid):
        c = self.app.clip_by_id(cid)
        return self.x(c["start"] + c["length"] / 2), self.y(c["track"])

    def click(self, cid, mods=0):
        self.app.draw()
        MODS["v"] = mods
        p = self.point(cid)
        self.app.last_click = (None, 0)
        self.app.on_mouse_down(p)
        self.app.on_mouse_up(p)
        MODS["v"] = 0
        self.app.last_click = (None, 0)

    def drag(self, p0, p1, mods=0):
        self.app.draw()
        MODS["v"] = mods
        self.app.on_mouse_down(p0)
        for i in range(1, 9):
            self.app.on_motion((p0[0] + (p1[0] - p0[0]) * i / 8, p0[1] + (p1[1] - p0[1]) * i / 8))
        self.app.on_mouse_up(p1)
        MODS["v"] = 0

    def key(self, k, mods=0):
        self.app.on_key(pg.event.Event(pg.KEYDOWN, key=k, mod=mods, unicode="", scancode=0))

    def double_click(self, point):
        for _ in range(2):
            self.app.on_mouse_down(point)
            self.app.on_mouse_up(point)

    def test_double_click_clip_toggles_audition(self):
        point = self.point("t0s1")
        self.double_click(point)
        self.assertIs(self.app.player.preview_asset, self.app.assets["stock:kick"])
        self.double_click(point)
        self.assertIsNone(self.app.player.preview_asset)
        self.assertIn("Audition stopped", self.app.status)

    def test_library_double_click_stops_sdl_preview_not_mix(self):
        player = self.app.player
        self.addCleanup(pg.mixer.quit)
        player._open_sdl(None)
        player.backend = "SDL"
        player.seek(1)
        player.toggle()
        transport = player._sdl["channel"]
        preview = player._sdl["preview_channel"]
        tile, sample = next((r, asset) for r, action, asset in self.app.hits
                            if action == "tile" and asset.id == "stock:crash")

        self.double_click(tile.center)
        self.assertIs(player.preview_asset, sample)
        self.assertTrue(preview.get_busy())
        self.double_click(tile.center)
        self.assertFalse(preview.get_busy())
        self.assertIsNone(player.preview_asset)
        self.assertTrue(transport.get_busy())
        self.assertTrue(player.playing)
        self.assertIn("Audition stopped", self.app.status)

    # tests
    def _overlaps(self):
        clips = self.app.project["clips"]
        found = []
        for i, a in enumerate(clips):
            for b in clips[i + 1:]:
                if a["track"] == b["track"] and a["start"] < b["start"] + b["length"] - 1e-6 \
                        and a["start"] + a["length"] > b["start"] + 1e-6:
                    found.append((a["id"], b["id"]))
        return found

    def test_magnet_keeps_the_channel_free(self):
        """Dropping a sample on another one glues its start to that clip's end."""
        from arrangement import factory_bank

        kick = factory_bank()["stock:kick"]           # 0.5 s
        self.app.write({**self.app.project, "clips": []})   # start on an empty desk
        for at in (1.0, 1.25, 1.45, 2.05, 2.45):
            self.app.place(kick, 0, at)
        starts = [round(c["start"], 2) for c in self.app.project["clips"]]
        self.assertEqual(starts, [1.0, 1.5, 2.0, 2.5, 3.0])
        self.assertEqual(self._overlaps(), [])
        self.app.place(kick, 0, 10.0)
        self.assertEqual(round(self.app.project["clips"][-1]["start"], 2), 10.0)
        first = self.app.project["clips"][0]
        drafts = self.app.magnet_group({first["id"]: {**first, "start": 1.5}})
        self.assertEqual(round(drafts[first["id"]]["start"], 2), 3.5)
        self.assertEqual(self._overlaps(), [])

    def test_new_project_clears_the_tracks_and_keeps_the_library(self):
        from arrangement import factory_bank

        before = len(self.app.assets)
        self.app.place(factory_bank()["stock:kick"], 0, 1.0)
        self.app.new_project("Fresh Start")
        self.assertEqual(self.app.project["title"], "Fresh Start")
        self.assertEqual(self.app.project["clips"], [])
        self.assertEqual(len(self.app.assets), before)

    def test_library_offer_visibility(self):
        """The sample-library offer: shown until the user ticks "do not show", stale flags healed."""
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            previous = os.environ.get("WHAM_I18N_SETTINGS")
            os.environ["WHAM_I18N_SETTINGS"] = folder
            try:
                from pathlib import Path as P

                import i18n
                settings = P(folder) / "settings.json"
                # an old build wrote "true" after a plain cancel: the offer must come back once
                settings.write_text('{"offer_samples": true}', encoding="utf-8")
                from arrangement import demo_project

                app = desk.DeskApp(demo_project()[0], dict(demo_project()[1]), start_audio=False, language="en")
                app.offer_library()
                self.assertTrue(app.dialog and app.dialog.get("kind") == "offer")
                self.assertFalse(i18n.load_settings().get("offer_samples"))
                # a deliberate "do not show" is respected
                app.dialog["checked"] = True
                app.dispatch("cancel")
                self.assertTrue(i18n.load_settings().get("offer_samples"))
                app.player.close()
                again = desk.DeskApp(demo_project()[0], dict(demo_project()[1]), start_audio=False, language="en")
                again.offer_library()
                self.assertIsNone(again.dialog)
                # the library button reopens it regardless
                again.offer_library(force=True)
                self.assertTrue(again.dialog and again.dialog.get("kind") == "offer")
                again.player.close()
            finally:
                if previous is None:
                    os.environ.pop("WHAM_I18N_SETTINGS", None)
                else:
                    os.environ["WHAM_I18N_SETTINGS"] = previous

    def test_renders_at_window_resolution(self):
        self.assertAlmostEqual(self.app.g.k, 1.5)
        self.assertEqual(self.app.screen.get_size(), (2070, 1290))
        self.assertGreaterEqual(self.app.font["ui"].get_height(), 24)  # 13 pt text rasterised at 150 %

    def test_frame_selection_and_ctrl_adds(self):
        self.drag((self.x(2.0), self.y(0)), (self.x(6.0), self.y(2)))
        first = {f"t{t}s{s}" for t in range(3) for s in (3, 5)}
        self.assertEqual(self.app.sel, first)
        self.drag((self.x(8.0), self.y(3)), (self.x(10.0), self.y(3)), pg.KMOD_CTRL)
        self.assertEqual(self.app.sel, first | {"t3s9"})

    def test_click_ctrl_shift_rules(self):
        self.click("t0s1")
        self.assertEqual(self.app.sel, {"t0s1"})
        self.click("t2s5", pg.KMOD_CTRL)
        self.assertEqual(self.app.sel, {"t0s1", "t2s5"})
        self.click("t2s5", pg.KMOD_CTRL)
        self.assertEqual(self.app.sel, {"t0s1"})
        self.click("t0s1")
        self.click("t2s5", pg.KMOD_SHIFT)
        self.assertEqual(self.app.sel, {f"t{t}s{s}" for t in range(3) for s in (1, 3, 5)})
        self.key(pg.K_a, pg.KMOD_CTRL)
        self.assertEqual(len(self.app.sel), 20)
        self.key(pg.K_ESCAPE)
        self.assertEqual(self.app.sel, set())

    def test_group_move_copy_and_undo(self):
        self.click("t0s1")
        self.click("t1s3", pg.KMOD_CTRL)
        p0 = self.point("t1s3")
        self.drag(p0, (p0[0] + 2 * self.app.scale, p0[1] + 2 * ROW))
        moved = {cid: (round(self.app.clip_by_id(cid)["start"], 2), self.app.clip_by_id(cid)["track"])
                 for cid in ("t0s1", "t1s3")}
        # the magnet pushes the group past the clips already on tracks 2 and 3
        self.assertEqual(moved, {"t0s1": (3.5, 2), "t1s3": (5.5, 3)})
        self.assertEqual(self._overlaps(), [])
        self.key(pg.K_z, pg.KMOD_CTRL)
        self.assertEqual(self.app.clip_by_id("t0s1")["start"], 1)
        self.click("t0s1")
        p0 = self.point("t0s1")
        self.drag(p0, (p0[0] + self.app.scale, p0[1]), pg.KMOD_CTRL)
        self.assertEqual(len(self.app.project["clips"]), 21)
        self.assertEqual(self.app.clip_by_id("t0s1")["start"], 1)

    def test_drop_outside_cancels_and_paste(self):
        self.click("t0s3")
        p0 = self.point("t0s3")
        self.drag(p0, (p0[0] + 150, 700))
        self.assertEqual(self.app.clip_by_id("t0s3")["start"], 3)
        self.key(pg.K_c, pg.KMOD_CTRL)
        self.app.player.seek(12.0)
        self.app.active = 6
        self.key(pg.K_v, pg.KMOD_CTRL)
        pasted = self.app.selected_clips()
        self.assertEqual((len(pasted), round(pasted[0]["start"], 3), pasted[0]["track"]), (1, 12.0, 6))


if __name__ == "__main__":
    unittest.main()
