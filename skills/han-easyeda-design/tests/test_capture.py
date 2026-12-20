"""Canvas-only signal checks. No real recording, desktop, audio or editor access."""
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from check_capture import SIZE, evaluate, check, sample_command


class Capture(unittest.TestCase):
    def test_weak_noise_is_not_motion(self):
        raw=b''.join(bytes([i])*SIZE for i in (1,5,2,4))
        self.assertEqual(evaluate(raw,0,1)['status'],'no_visible_change')

    def test_motion_then_return(self):
        raw=bytes(SIZE)+bytes([255])*SIZE+bytes(SIZE*2)
        self.assertEqual(evaluate(raw,4,5)['status'],'change_observed')
        self.assertEqual(evaluate(raw,4,5)['peak_sample_s'],4.25)
        self.assertEqual(evaluate(raw,4,7)['status'],'insufficient_frames')
        with self.assertRaises(ValueError):
            evaluate(raw[:-1],4,5)

    def test_filters_and_bounds(self):
        roi=(.45,.22,.95,.78)
        args=sample_command('ffmpeg','test.mp4',roi,0,2)
        self.assertIn('crop=iw*0.50000000:ih*0.56000000:iw*0.45000000:ih*0.22000000',args[args.index('-vf')+1])
        for invalid,a,b in [(roi,0,.01),(roi,2,1),(roi,-1,2),(roi,0,61),((0,0,1,1.5),0,1),
                            ((0,0,math.nan,1),1,2),((.9,.1,.1,.9),0,1)]:
            with self.assertRaises(ValueError):
                sample_command('ffmpeg','test.mp4',invalid,a,b)

    def test_one_transition_cannot_excuse_frozen_pan(self):
        static=SimpleNamespace(stdout=bytes(SIZE*4),returncode=0)
        moving=SimpleNamespace(stdout=bytes(SIZE)+bytes([255])*SIZE*3,returncode=0)
        with tempfile.TemporaryDirectory() as d, patch('check_capture.subprocess.run',side_effect=[static,moving]):
            video=Path(d)/'test.mp4'
            video.touch()
            result=check(video,[.5,0,1,1],[(1,2),(3,4)],ffmpeg='ffmpeg')
            self.assertEqual(result['status'],'review')
            self.assertEqual([w['status'] for w in result['windows']],['no_visible_change','change_observed'])


if __name__=='__main__':
    unittest.main()
