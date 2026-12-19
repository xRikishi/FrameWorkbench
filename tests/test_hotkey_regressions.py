import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLAYER_JS = PROJECT_ROOT / "static" / "player.js"


class HotkeyRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = PLAYER_JS.read_text(encoding="utf-8")

    def test_save_shortcut_uses_physical_key_codes(self):
        self.assertIn('code === "KeyR"', self.source)
        self.assertIn('code === "KeyS"', self.source)

    def test_hotkeys_are_captured_before_element_handlers(self):
        self.assertIn('window.addEventListener("keydown", handleGlobalKeydown, true)', self.source)
        self.assertNotIn('document.addEventListener("keydown", handleGlobalKeydown, true)', self.source)

    def test_selects_and_secondary_sliders_do_not_disable_save_shortcut(self):
        self.assertIn('if ((isSelect || isSecondaryRange) && !isSaveKey) return;', self.source)
        self.assertIn('input:not([type=\'range\']), textarea', self.source)

    def test_save_waits_for_pending_frame_navigation_and_seek(self):
        save_start = self.source.index("  async function saveCurrentFrame()")
        save_end = self.source.index("  async function pollSaveTask", save_start)
        save_function = self.source[save_start:save_end]
        self.assertIn("await waitForPendingNavigation();", save_function)
        self.assertIn("if (state.path !== requestedPath)", save_function)

    def test_seek_actions_are_tracked_until_media_seek_completes(self):
        seek_start = self.source.index("  function seekBy(seconds)")
        seek_end = self.source.index("  function bufferedAhead", seek_start)
        self.assertIn("trackSeek(time);", self.source[seek_start:seek_end])
        self.assertIn("state.pendingSeekPromise = pending;", self.source)

    def test_frame_step_operation_is_tracked_as_one_navigation(self):
        self.assertIn("return trackNavigation(performStepFrames(amount));", self.source)
        self.assertIn("await performShowFrame(current + amount, true);", self.source)


if __name__ == "__main__":
    unittest.main()
