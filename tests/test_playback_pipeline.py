import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLAYER = (ROOT / "static" / "player.js").read_text(encoding="utf-8")
APP = (ROOT / "app.py").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "style.css").read_text(encoding="utf-8")


class PlaybackPipelineRegressionTests(unittest.TestCase):
    def test_artificial_buffer_warmup_is_removed(self):
        self.assertNotIn("waitForBuffer", PLAYER)
        self.assertNotIn("speedWarmup", PLAYER)
        self.assertNotIn("Buffer warm-up for", PLAYER)

    def test_play_starts_without_waiting_for_a_buffer(self):
        start = PLAYER.index("  async function play() {")
        end = PLAYER.index("\n  function notifyPlaybackState", start)
        block = PLAYER[start:end]
        self.assertIn("await video.play();", block)
        self.assertNotIn("waitForBuffer", block)
        self.assertNotIn("video.pause()", block)

    def test_speed_change_does_not_pause_or_restart_video(self):
        start = PLAYER.index("  async function setSpeed(value)")
        end = PLAYER.index("\n  function startAnimation()", start)
        block = PLAYER[start:end]
        self.assertIn("applyPlaybackRate(video);", block)
        self.assertNotIn("video.pause()", block)
        self.assertNotIn("video.play()", block)
        self.assertNotIn("waitForBuffer", block)

    def test_media_url_is_keyed_by_source_signature(self):
        self.assertIn('mediaParams.set("v", state.info.signature)', PLAYER)
        self.assertIn('`/animation-proxy?${mediaQuery}`', PLAYER)
        self.assertIn('`/media?${mediaQuery}`', PLAYER)

    def test_media_responses_keep_range_and_use_versioned_cache(self):
        self.assertIn('conditional=True,', APP)
        self.assertIn('etag=True,', APP)
        self.assertIn('private, max-age=1800, immutable', APP)
        self.assertIn('response.headers["Accept-Ranges"] = "bytes"', APP)
        self.assertIn('requested_signature != current_signature', APP)

    def test_loading_indicator_does_not_intercept_controls(self):
        self.assertIn("pointer-events: none", CSS)

    def test_native_video_preload_remains_enabled(self):
        self.assertIn('$("video").preload = "auto"', PLAYER)
        self.assertIn('preload="auto"', (ROOT / "templates" / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
