import csv
import gzip
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from services.premium_archive_service import IST, combined_history, search_contracts, _read_files


class PremiumArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, PREMIUM_OPTIONS_ARCHIVE=self.temp.name)
        self.env.start()
        self.start = int(datetime(2026, 11, 20, 9, 15, tzinfo=IST).timestamp())
        self.folder = Path(self.temp.name) / '2026-11-23'
        self.folder.mkdir()
        for kind, prices in [('CE', [220, 280, 190, 220]), ('PE', [220, 223.75, 200, 220])]:
            with gzip.open(self.folder / f'NIFTY26NOV25800{kind}_2026-11-20_2026-11-20_5S.csv.gz', 'wt', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['timestamp', 'open', 'high', 'low', 'close', 'volume'])
                for offset, price in zip([0, 5, 10, 300], prices):
                    writer.writerow([self.start + offset, price, price + 50, price - 50, price, 10])
                if kind == 'CE':
                    writer.writerow([self.start + 15, 999, 999, 999, 999, 10])

    def tearDown(self):
        self.env.stop()
        _read_files.cache_clear()
        self.temp.cleanup()

    def history(self, interval='5m'):
        return combined_history('NIFTY23NOV2625800CE', 'NIFTY23NOV2625800PE', interval,
                                self.start, self.start + 600)

    def test_keeps_five_second_excursions_and_bucket_boundary(self):
        result = self.history()
        self.assertEqual(result['paired_samples'], 4)
        self.assertEqual(result['bars'][0], dict(time=self.start, open=440, high=503.75,
                                               low=390, close=390, volume=60))
        self.assertEqual(result['bars'][1]['time'], self.start + 300)
        self.assertEqual(len(self.history('5s')['bars']), 4)

    def test_search_maps_monthly_filename_to_expiry_folder(self):
        rows = search_contracts('25800 CE', '2026-11-23')
        self.assertEqual([row['symbol'] for row in rows], ['NIFTY23NOV2625800CE'])

    def test_missing_leg_and_invalid_contract_are_explicit(self):
        with self.assertRaises(FileNotFoundError):
            combined_history('NIFTY23NOV2625800CE', 'NIFTY23NOV2625900PE', '5m', self.start, self.start + 600)
        with self.assertRaises(ValueError):
            combined_history('../../secret', 'NIFTY23NOV2625800PE', '5m', self.start, self.start + 600)
        with self.assertRaises(ValueError):
            self.history('1s')


if __name__ == '__main__':
    unittest.main()
