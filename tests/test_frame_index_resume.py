import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules import frame_index
from modules.frame_index import _RECORD


class FrameIndexResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.index_dir = self.root / "indexes"
        self.index_dir.mkdir()
        self.index_patch = patch.object(frame_index, "INDEX_DIR", self.index_dir)
        self.index_patch.start()
        self.source = self.root / "sample.mp4"
        self.source.write_bytes(b"source-video")
        self.data_path, self.meta_path = frame_index.index_paths(self.source)
        self.temp_path = self.data_path.with_suffix(".frames.tmp")
        self.checkpoint_path = self.data_path.with_suffix(".progress.json")

    def tearDown(self):
        self.index_patch.stop()
        self.temp_dir.cleanup()

    def write_checkpoint(self):
        records = [
            _RECORD.pack(0.0, 1),
            _RECORD.pack(0.04, 0),
            _RECORD.pack(0.08, 0),
            _RECORD.pack(0.12, 1),
        ]
        self.temp_path.write_bytes(b"".join(records))
        self.checkpoint_path.write_text(json.dumps({
            "signature": frame_index.file_signature(self.source),
            "count": len(records),
            "last_timestamp": 0.12,
            "last_keyframe_index": 3,
            "last_keyframe_timestamp": 0.12,
            "record_size": _RECORD.size,
        }), encoding="utf-8")

    def test_valid_checkpoint_can_be_resumed(self):
        self.write_checkpoint()
        self.assertTrue(frame_index.index_resume_available(self.source))

    def test_checkpoint_is_rejected_when_source_changes(self):
        self.write_checkpoint()
        self.source.write_bytes(b"changed-video-source")
        self.assertFalse(frame_index.index_resume_available(self.source))

    def test_uncheckpointed_tail_is_truncated_to_durable_count(self):
        self.write_checkpoint()
        with self.temp_path.open("ab") as handle:
            handle.write(_RECORD.pack(0.16, 0))
        self.assertTrue(frame_index.index_resume_available(self.source))
        self.assertEqual(self.temp_path.stat().st_size, 4 * _RECORD.size)


if __name__ == "__main__":
    unittest.main()
