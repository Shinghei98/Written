"""Run with Python 3 and FFmpeg. No app account, network or private imagery."""
import json
import struct
import subprocess
import unittest
from fractions import Fraction
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "Written" / "Resources"
MOVIE = ASSETS / "GardenFilm.mp4"
SHEET = ASSETS / "GardenAperture.png"


class GardenFilmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = json.loads((ASSETS / "GardenPlacement.json").read_text())
        cls.matte = subprocess.check_output([
            "ffmpeg", "-v", "error", "-xerror", "-i", str(SHEET),
            "-f", "rawvideo", "-pix_fmt", "ya8", "-"
        ])[1::2]

    def weight(self, frame, x, y):
        # Blender frame numbers start at one. Read tile rows from the top.
        if frame < 361:
            return 0
        row, col = divmod(frame - 361, 12)
        return self.matte[(row * 512 + int(y * 512)) * 3456 + col * 288 + int(x * 288)]

    def test_shared_movie(self):
        # Check every presentation timestamp through the reframe splice.
        packets = subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", str(MOVIE), "-map", "0:v:0", "-map", "0:a:0",
            "-c", "copy", "-f", "framecrc", "-"
        ], text=True).splitlines()
        self.assertIn("#codec_id 0: h264", packets)
        self.assertIn("#dimensions 0: 720x1280", packets)
        self.assertIn("#codec_id 1: aac", packets)
        timebases = [Fraction(line.split(": ")[1]) for line in packets if line.startswith("#tb ")]
        records = [line.split(",") for line in packets if not line.startswith("#")]
        video_times = sorted(int(p[2]) * timebases[0] for p in records if p[0].strip() == "0")
        self.assertEqual(video_times, [Fraction(frame, 24) for frame in range(456)])
        audio_end = max(int(p[2]) + int(p[3]) for p in records if p[0].strip() == "1")
        self.assertAlmostEqual(float(audio_end * timebases[1]), 19, delta=1 / 24)
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(MOVIE),
                        "-f", "null", "-"], check=True)

    def test_geometry_and_mask(self):
        self.assertEqual(struct.unpack_from(">II", SHEET.read_bytes(), 16), (3456, 4096))
        self.assertEqual(len(self.matte), 3456 * 4096)
        self.assertEqual([self.layout[k] for k in ("width", "height", "fps")], [1080, 1920, 24])
        poses = self.layout["frames"]
        self.assertEqual([p["frame"] for p in poses], list(range(361, 457)))
        for p in poses:
            self.assertAlmostEqual(p["width"] / p["height"], 512 / 875, places=5)
            self.assertGreater(p["height"], 1200)
            for pos, size, limit in [("x", "width", 1080), ("y", "height", 1920)]:
                self.assertTrue(p[size] / 2 <= p[pos] <= limit - p[size] / 2)
            for x, y in [(.03, .5), (.95, .5), (.5, .05), (.5, .95)]:
                self.assertEqual(self.weight(p["frame"], x, y), 0)

    def test_open_plate_matches_matte_and_placement(self):
        # Detect the old wider white card behind a newly narrowed matte, or a
        # shifted matte that would leave a strip of the plate on the artwork.
        frames = (411, 425, 456)
        select = "+".join(f"eq(n\\,{n - 1})" for n in frames)
        w, h = 288, 512
        plates = subprocess.check_output([
            "ffmpeg", "-v", "error", "-xerror", "-i", str(MOVIE),
            "-vf", f"select={select},scale={w}:{h}", "-fps_mode", "passthrough",
            "-f", "rawvideo", "-pix_fmt", "gray", "-"
        ])
        self.assertEqual(len(plates), len(frames) * w * h)
        for i, frame in enumerate(frames):
            p = self.layout["frames"][frame - 361]
            cx, cy = p["x"] / self.layout["width"], p["y"] / self.layout["height"]
            mx, my = int(cx * w), int(cy * h)
            start = i * w * h
            plate = plates[start:start + w * h]
            for scan, matte, center, size, dimension in [
                (plate[my * w:(my + 1) * w], [self.weight(frame, x / w, cy) for x in range(w)],
                 cx * w, p["width"], self.layout["width"]),
                (plate[mx::w], [self.weight(frame, cx, y / h) for y in range(h)],
                 cy * h, p["height"], self.layout["height"]),
            ]:
                half = len(scan) * size / dimension / 2
                for step in (-1, 1):
                    indices = range(int(center), -1 if step < 0 else len(scan), step)
                    expected = center + step * half
                    for pixels, threshold in ((scan, 200), (matte, 127)):
                        edge = next(j for j in indices if pixels[j] < threshold)
                        self.assertAlmostEqual(edge, expected, delta=2, msg=f"frame {frame}")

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
