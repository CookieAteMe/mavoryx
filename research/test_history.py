from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from research import history


def zipped(name: str, content: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, content)
    return output.getvalue()


class HistoryContractTests(unittest.TestCase):
    def test_url_construction_is_fixed_to_supported_assets(self):
        self.assertEqual(
            history.relative('BTCUSDT', 'markPriceKlines', '2026-11'),
            'markPriceKlines/BTCUSDT/15m/BTCUSDT-15m-2026-11.zip',
        )
        self.assertEqual(
            history.relative('ETHUSDT', 'fundingRate', '2026-11'),
            'fundingRate/ETHUSDT/ETHUSDT-fundingRate-2026-11.zip',
        )
        for pair, kind, period in (('OTHER', 'klines', '2026-11'),
                                   ('BTCUSDT', 'openInterest', '2026-11'),
                                   ('BTCUSDT', 'klines', '2026-13')):
            with self.subTest(pair=pair, kind=kind, period=period), self.assertRaises(ValueError):
                history.relative(pair, kind, period)

    def test_month_list_uses_complete_months_and_exclusive_end(self):
        self.assertEqual(list(history.months('2024-12', '2025-03')),
                         ['2024-12', '2025-01', '2025-02'])
        for start, stop in (('2025-01', '2025-01'), ('2025-02', '2025-01'),
                            ('2099-11', '2099-12')):
            with self.subTest(start=start, stop=stop), self.assertRaises(ValueError):
                list(history.months(start, stop))

    def test_funding_rows_floor_subsecond_settlement_and_sort(self):
        lines = ['calc_time,funding_interval_hours,last_funding_rate']
        start = 1793491200000
        for index in range(90):
            lines.append(f'{start + index * 8 * 3_600_000 + 3},8,0.00010000')
        content = '\n'.join([lines[0], *reversed(lines[1:])]) + '\n'
        rows, reordered = history.checked_rows(
            zipped('BTCUSDT-fundingRate-2026-11.csv', content),
            'BTCUSDT-fundingRate-2026-11.zip', 'fundingRate', '2026-11')
        self.assertEqual(len(rows), 90)
        self.assertTrue(reordered)
        self.assertEqual(rows[0][0], str(start + 3))

    def test_incomplete_candle_month_is_rejected(self):
        lines = [history.HEADER]
        start = int(history.month('2026-11').timestamp() * 1000)
        for index in range(2879):
            open_ms = start + index * history.BAR
            lines.append(f'{open_ms},100,101,99,100,1,{open_ms + history.BAR - 1},100,1,0.5,50,0')
        body = zipped('BTCUSDT-15m-2026-11.csv', '\n'.join(lines) + '\n')
        with self.assertRaisesRegex(ValueError, 'incomplete UTC month'):
            history.checked_rows(body, 'BTCUSDT-15m-2026-11.zip', 'klines', '2026-11')

    def test_bad_checksum_rejected_before_archive_read(self):
        body = b'not a zip'
        with self.assertRaisesRegex(ValueError, 'invalid checksum'):
            history.verify(body, (hashlib.sha256(b'other').hexdigest() + ' data.zip').encode(), 'data.zip')

    def test_missing_input_never_downloads_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(history, 'download', side_effect=AssertionError('unexpected network')):
                with self.assertRaises(FileNotFoundError):
                    history.read('BTCUSDT', 'klines', '2026-11', data=Path(tmp))



class ArchiveRepairTests(unittest.TestCase):
    """Exercise the monthly and daily ZIP path together without network access."""

    def test_only_verified_full_days_may_repair_a_month(self):
        # Smallest possible UTC calendar month. Use a synthetic, unlocked period.
        month = '2023-02'
        start = int(history.month(month).timestamp() * 1000)
        symbol, kind = 'ETHUSDT', 'markPriceKlines'
        monthly = history.relative(symbol, kind, month)
        daily = 'daily/' + history.daily(symbol, kind, month + '-02')

        def row(index):
            ms = start + index * history.BAR
            return f'{ms},100,101,99,100,0,{ms + history.BAR - 1},0,0,0,0,0'

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)

            def write_archive(rel, rows):
                path = folder / 'raw' / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                content = history.HEADER + '\n' + '\n'.join(rows) + '\n'
                body = zipped(path.stem + '.csv', content)
                path.write_bytes(body)
                checksum = hashlib.sha256(body).hexdigest()
                path.with_suffix('.zip.CHECKSUM').write_text(f'{checksum}  {path.name}\n')

            rows = [row(i) for i in range(28 * 96)]
            write_archive(monthly, rows[:96] + rows[192:])
            with self.assertRaises(FileNotFoundError):
                history.read(symbol, kind, month, data=folder)
            write_archive(daily, rows[96:192])
            restored, source = history.read(symbol, kind, month, data=folder)
            self.assertEqual([','.join(r) for r in restored], rows)
            self.assertEqual([f['path'] for f in source['supplements']], [daily])
            write_archive(monthly, rows[:97] + rows[192:])
            with self.assertRaises(ValueError):
                history.read(symbol, kind, month, data=folder)
            write_archive(monthly, [*rows, rows[0]])
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                history.read(symbol, kind, month, data=folder)


if __name__ == '__main__':
    unittest.main()
