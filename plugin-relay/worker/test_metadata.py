
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from wave import open as open_wave
from notes import measured_duration
from browser import verified_sent_fields

class Metadata(unittest.TestCase):
    def test_missing_and_ambiguous(self):
        self.assertEqual(verified_sent_fields('7:05 PM, 1/2/2026','America/New_York'),
                         {'sent_at':'7:05 PM (America/New_York)','sent_timezone':'America/New_York'})
        self.assertEqual(verified_sent_fields(None,'America/New_York'),{})
        self.assertEqual(verified_sent_fields('2026-02-13, 19:05',None),
                         {'sent_at':'2026-02-13, 19:05','sent_date':'2026-02-13'})

    def test_duration_from_file(self):
        with TemporaryDirectory() as folder:
            file=Path(folder)/'fixture.wav'
            with open_wave(str(file),'wb') as w:
                w.setparams((1,2,8000,0,'NONE','not compressed'))
                w.writeframes(bytes(12000*2))
            self.assertAlmostEqual(measured_duration(file),1.5,places=3)
            file.write_bytes(b'broken')
            self.assertIsNone(measured_duration(file))
            self.assertIsNone(measured_duration(None))
