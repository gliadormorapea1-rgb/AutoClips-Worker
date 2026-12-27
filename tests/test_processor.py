import tempfile
import unittest
from pathlib import Path

from autoclips_worker.processor import choose_highlight_window, _srt_timestamp, write_srt


class ClipProcessorTests(unittest.TestCase):
    def test_selects_window_with_more_speech(self):
        segments = [
            {"start": 0, "end": 8, "text": "كلام قليل"},
            {"start": 90, "end": 118, "text": "شرح طويل ومفيد " * 10},
        ]
        start, length = choose_highlight_window(segments, 120)
        self.assertEqual(start, 60.0)
        self.assertEqual(length, 60.0)

    def test_short_video_uses_full_duration(self):
        segments = [{"start": 0, "end": 18, "text": "شرح"}]
        self.assertEqual(choose_highlight_window(segments, 18), (0.0, 18.0))

    def test_rejects_video_without_speech(self):
        with self.assertRaises(ValueError):
            choose_highlight_window([], 90)

    def test_timestamp_format(self):
        self.assertEqual(_srt_timestamp(65.432), "00:01:05,432")

    def test_writes_arabic_srt(self):
        segments = [{"start": 5, "end": 9, "text": "هذا اختبار للترجمة العربية"}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "captions.srt"
            write_srt(segments, 0, 20, path)
            data = path.read_text(encoding="utf-8")
        self.assertIn("1\n00:00:05,000 --> 00:00:09,000", data)
        self.assertIn("للترجمة العربية", data)


if __name__ == "__main__":
    unittest.main()
