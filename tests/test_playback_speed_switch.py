import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAYER = (ROOT / "static" / "player.js").read_text(encoding="utf-8")


class PlaybackSpeedSwitchTests(unittest.TestCase):
    def test_selected_speed_is_reapplied_after_media_metadata_and_canplay(self):
        self.assertIn("function applyPlaybackRate(video = $(\"video\"))", PLAYER)
        self.assertIn("video.defaultPlaybackRate = speed", PLAYER)
        self.assertIn("video.playbackRate = speed", PLAYER)
        self.assertIn('addEventListener("loadedmetadata", () => {\n      const video = $("video");\n      applyPlaybackRate(video);', PLAYER)
        self.assertIn('addEventListener("canplay", () => {\n      applyPlaybackRate($("video"));', PLAYER)

    def test_speed_preference_is_not_overwritten_by_the_next_file_session(self):
        self.assertIn("state.playbackRate = speed", PLAYER)
        restore_start = PLAYER.index("  function restoreSavedSession(")
        restore_end = PLAYER.index("  function flushSessionOnExit", restore_start)
        restore_block = PLAYER[restore_start:restore_end]
        self.assertNotIn("saved.playback_rate", restore_block)
        self.assertNotIn("playback_rate:", PLAYER)

    def test_custom_speed_is_reflected_in_the_dropdown(self):
        self.assertIn('$("speedSelect").value = preset ? preset.value : "custom"', PLAYER)


if __name__ == "__main__":
    unittest.main()
