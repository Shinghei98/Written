"""Run with Python 3 and FFmpeg. No app account, network or private imagery."""
import json
import subprocess
import unittest
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "Written" / "Resources"
MOVIE = ASSETS / "GardenFilm.mp4"
SHEET = ASSETS / "GardenAperture.png"


def media(path):
    data = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)
    ])
    return {s["codec_type"]: s for s in json.loads(data)["streams"]}


class GardenFilmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = json.loads((ASSETS / "GardenPlacement.json").read_text())
        cls.matte = subprocess.check_output([
            "ffmpeg", "-v", "error", "-xerror", "-i", str(SHEET),
            "-f", "rawvideo", "-pix_fmt", "gray", "-"
        ])

    def weight(self, frame, x, y):
        # Blender frame numbers start at one. Read tile rows from the top.
        if frame < 361:
            return 0
        row, col = divmod(frame - 361, 12)
        return self.matte[(row * 512 + int(y * 512)) * 3456 + col * 288 + int(x * 288)]

    def test_shared_movie(self):
        streams = media(MOVIE)
        v = streams["video"]
        self.assertEqual((v["width"], v["height"], v["codec_name"]), (720, 1280, "h264"))
        self.assertEqual((int(v["nb_frames"]), v["r_frame_rate"]), (456, "24/1"))
        self.assertAlmostEqual(float(streams["audio"]["duration"]), 19, delta=1 / 24)
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(MOVIE),
                        "-f", "null", "-"], check=True)

    def test_geometry_and_mask(self):
        v = media(SHEET)["video"]
        self.assertEqual((v["width"], v["height"]), (3456, 4096))
        self.assertEqual(len(self.matte), 3456 * 4096)
        self.assertEqual([self.layout[k] for k in ("width", "height", "fps")], [1080, 1920, 24])
        poses = self.layout["frames"]
        self.assertEqual([p["frame"] for p in poses], list(range(361, 457)))
        for p in poses:
            self.assertAlmostEqual(p["width"] / p["height"], 5 / 8, places=5)
            self.assertGreater(p["height"], 1200)
            for pos, size, limit in [("x", "width", 1080), ("y", "height", 1920)]:
                self.assertTrue(p[size] / 2 <= p[pos] <= limit - p[size] / 2)
            for x, y in [(.03, .5), (.95, .5), (.5, .05), (.5, .95)]:
                self.assertEqual(self.weight(p["frame"], x, y), 0)

    def test_two_different_fronts_and_scrubbing(self):
        # Difference between two opposite-color inputs after the same alpha
        # blend is exactly the mask. No previous frame or owner is needed.
        def delta(frame, y):
            m = self.weight(frame, .5, y) / 255
            def result(front):
                return round((1 - m) * 88 + m * front)
            return result(255) - result(0)

        for f in (456, 332, 374, 388, 361, 425, 382, 360, 456):
            middle = delta(f, .48)
            ends = [delta(f, y) for y in (.24, .72)]
            if f <= 374:
                self.assertEqual([middle, *ends], [0, 0, 0])
            elif f < 390:
                self.assertGreater(middle, 100)
                self.assertEqual(ends, [0, 0])
            else:
                self.assertGreater(min(middle, *ends), 250)

    def test_closed_frame_hold(self):
        # The playback stop at 15.625 s is frame 376 in this 24 fps film.
        # Test whole aperture tiles, including edges that a center probe misses.
        def any_face(frame):
            row, col = divmod(frame - 361, 12)
            for y in range(row * 512, (row + 1) * 512):
                start = y * 3456 + col * 288
                if any(self.matte[start:start + 288]):
                    return True
            return False

        first_visible = next(frame for frame in range(361, 457) if any_face(frame))
        self.assertEqual(first_visible, 377)

    def test_symmetric_opening(self):
        def first(y):
            return next(f for f in range(361, 457) if self.weight(f, .5, y) >= 100)
        middle = first(.48)
        upper, lower = first(.31), first(.65)
        top, bottom = first(.20), first(.76)
        self.assertTrue(375 < middle < min(upper, lower) <= max(upper, lower) < min(top, bottom))
        self.assertLessEqual(max(top, bottom), 402)
        self.assertLessEqual(abs(upper - lower), 2)
        self.assertLessEqual(abs(top - bottom), 2)


if __name__ == "__main__":
    unittest.main()
