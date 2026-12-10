import copy
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from refresh import (parse_fred_csv, parse_fred_json, parse_eia_html, parse_eia_json,
                     validate_observations, refresh_state, atomic_json, safe_error)
from build import build

NOW = '2026-12-10T22:17:00Z'
TODAY = dt.date(2026, 12, 10)


def seed():
    return json.loads((ROOT / 'tests/fixtures/initial-data.json').read_text())


def eia_table(price='6.99', state='Texas', unit='Cents per Kilowatthour'):
    return f'''<html><h2>Table 5.6.A. Average Price of Electricity to Ultimate Customers by End-Use Sector,
    by State, September 2026 and 2025 ({unit})</h2><table><tr><th></th><th colspan="2">Residential</th>
    <th colspan="2">Commercial</th><th colspan="2">Industrial</th><th colspan="2">Transportation</th><th colspan="2">All Sectors</th></tr>
    <tr><td>{state}</td><td>15.91</td><td>15.77</td><td>8.96</td><td>8.63</td><td>{price}</td><td>6.56</td>
    <td>6.77</td><td>3.75</td><td>11.00</td><td>10.38</td></tr></table></html>'''


class RefreshTests(unittest.TestCase):
    def test_fred_csv_missing_daily_values_are_not_zero(self):
        text = 'observation_date,DGS10\n2026-12-04,5.01\n2026-12-05,.\n2026-12-06,\n2026-12-07,5.01\n'
        self.assertEqual(parse_fred_csv(text, 'DGS10'), [['2026-12-04', 5.01], ['2026-12-07', 5.01]])

    def test_fred_csv_wrong_series_and_html_are_rejected(self):
        for text in ['DATE,WRONG\n2026-12-04,5\n', '<html>Access denied</html>']:
            with self.assertRaises(ValueError):
                parse_fred_csv(text, 'DGS10')

    def test_fred_api_parser(self):
        self.assertEqual(parse_fred_json(json.dumps({'observations': [{'date': '2026-12-08', 'value': '5.01'}, {'date': '2026-12-09', 'value': '.'}]})), [['2026-12-08', 5.01]])

    def test_eia_selects_current_texas_industrial_not_residential(self):
        self.assertEqual(parse_eia_html(eia_table()), [['2026-09-01', 6.99]])

    def test_eia_layout_units_state_and_missing_value_fail_closed(self):
        for text in [eia_table(state='Oklahoma'), eia_table(price='--'), eia_table(unit='dollars per MWh'), eia_table().replace('Commercial', 'Unknown')]:
            with self.assertRaises(ValueError):
                parse_eia_html(text)

    def test_eia_api_state_sector_and_units(self):
        item = {'stateid': 'TX', 'sectorid': 'IND', 'period': '2026-09', 'price': '6.99', 'price-units': 'cents per kilowatthour'}
        self.assertEqual(parse_eia_json(json.dumps({'response': {'data': [item]}})), [['2026-09-01', 6.99]])
        for key, wrong in [('stateid', 'CA'), ('sectorid', 'RES'), ('price-units', 'dollars per kWh')]:
            with self.assertRaises(ValueError):
                parse_eia_json(json.dumps({'response': {'data': [{**item, key: wrong}]}}))

    def test_monthly_history_gaps_are_rejected(self):
        a = seed()['sources']['production']['observations']
        with self.assertRaises(ValueError):
            validate_observations('production', a[:100] + a[101:], today=TODAY)

    def test_nan_future_duplicate_and_older_responses_rejected(self):
        previous = [['2026-12-08', 5.01]]
        for rows in [[['2026-12-09', float('nan')]], [['2035-01-01', 5]], [['2026-12-08', 5], ['2026-12-08', 6]], [['2026-12-07', 5]]]:
            with self.assertRaises(ValueError):
                validate_observations('treasury', rows, previous, today=TODAY)

    def test_partial_failure_preserves_source_and_allows_other_updates(self):
        old = seed()
        old['sources']['treasury']['last_success_at'] = '2026-12-09T22:17:00Z'
        def fetcher(key):
            if key == 'treasury':
                raise urllib.error.HTTPError('https://private?api_key=SECRET', 503, 'Unavailable', {}, None)
            if key == 'electricity':
                return [['2026-10-01', 7.1]]
            return old['sources'][key]['observations']
        with patch.dict('os.environ', {'GITHUB_ACTIONS': 'true'}):
            new, errors = refresh_state(old, fetcher, NOW)
        self.assertEqual(errors, ['treasury'])
        self.assertEqual(new['sources']['treasury']['observations'], old['sources']['treasury']['observations'])
        self.assertEqual(new['sources']['treasury']['last_success_at'], old['sources']['treasury']['last_success_at'])
        self.assertEqual(new['sources']['treasury']['last_attempt_at'], NOW)
        self.assertEqual(new['sources']['electricity']['observations'], [['2026-09-01', 6.99], ['2026-10-01', 7.1]])
        self.assertEqual(new['sources']['production']['last_success_at'], NOW)
        self.assertEqual(new['pipeline_status'], 'degraded')
        self.assertTrue(new['schedule_configured'])
        self.assertNotIn('SECRET', json.dumps(new))
        self.assertIsNone(old['last_attempt_at'])

    def test_successful_unchanged_monthly_check_keeps_observation_date(self):
        old = seed()
        new, errors = refresh_state(old, lambda k: old['sources'][k]['observations'], NOW)
        self.assertEqual(errors, [])
        self.assertEqual(new['last_complete_success_at'], NOW)
        self.assertEqual(new['sources']['production']['observations'][-1][0], '2026-10-01')
        self.assertEqual(new['sources']['production']['last_success_at'], NOW)

    def test_full_outage_keeps_cache_and_previous_complete_success(self):
        old = seed()
        old['last_complete_success_at'] = '2026-12-09T22:17:00Z'
        def fail(_):
            raise TimeoutError()
        new, errors = refresh_state(old, fail, NOW)
        self.assertEqual(len(errors), 4)
        self.assertEqual(new['last_complete_success_at'], old['last_complete_success_at'])
        for key in old['sources']:
            self.assertEqual(new['sources'][key]['observations'], old['sources'][key]['observations'])
            self.assertEqual(new['sources'][key]['status'], 'error')

    def test_validation_failure_is_not_a_successful_check(self):
        old = seed()
        new, errors = refresh_state(old, lambda k: [] if k == 'production' else old['sources'][k]['observations'], NOW)
        self.assertIn('production', errors)
        self.assertIsNone(new['sources']['production']['last_success_at'])
        self.assertEqual(new['sources']['production']['observations'], old['sources']['production']['observations'])

    def test_atomic_write_and_standalone_build(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp) / 'cache.json'
            atomic_json(data, seed())
            page = build(data, ROOT / 'site/template.html', Path(temp) / 'index.html')
            self.assertIn('Build the Fab or Wait?', page)
            self.assertNotIn('__FAB_DATA_JSON__', page)
            self.assertIn('2026-12-08', page)
            self.assertFalse(list(Path(temp).glob('.refresh-*')))

    def test_secret_bearing_errors_are_redacted(self):
        for exc in [ValueError('SECRET'), RuntimeError('SECRET'), urllib.error.URLError('https://test?key=SECRET')]:
            self.assertNotIn('SECRET', safe_error(exc))


if __name__ == '__main__':
    unittest.main()
