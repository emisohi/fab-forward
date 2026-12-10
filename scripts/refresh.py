#!/usr/bin/env python3
"""Fetch public observations, validate them, and retain last-good data per source."""
from __future__ import annotations

import argparse
import copy
import csv
import datetime as dt
import io
import json
import math
import os
from pathlib import Path
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
EIA_PAGE = 'https://www.eia.gov/electricity/monthly/epm_table_grapher.php?t=epmt_5_6_a'
SERIES = {'treasury': 'DGS10', 'utilization': 'CAPUTLG3344S', 'production': 'IPG3344S'}
BOUNDS = {'treasury': (-2, 30), 'utilization': (0, 150), 'production': (0, 1e8), 'electricity': (0, 100)}
MONTHS = {name: i for i, name in enumerate(('January','February','March','April','May','June','July','August','September','October','November','December'), 1)}


def utc_now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def download(url):
    """Do not print URLs: configured API URLs can contain secrets."""
    request = urllib.request.Request(url, headers={'User-Agent': 'FabForwardResearch/1.0 (academic economic data dashboard)', 'Accept': '*/*'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                content = response.read(10_000_001)
            if len(content) > 10_000_000:
                raise ValueError('Source response exceeds size limit')
            return content.decode('utf-8-sig')
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(1 + attempt)
    raise RuntimeError('Download failed')


def parse_fred_csv(text, series):
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or series not in reader.fieldnames:
        raise ValueError('Unexpected FRED CSV header')
    date_field = next((name for name in reader.fieldnames if name.lower() in ('observation_date', 'date')), None)
    if not date_field:
        raise ValueError('Missing FRED observation-date column')
    rows = []
    for row in reader:
        value = (row.get(series) or '').strip()
        if value in ('', '.'):
            continue
        date = row.get(date_field, '').strip()
        if date >= '2000-01-01':
            rows.append([date, float(value)])
    return rows


def parse_fred_json(text):
    payload = json.loads(text)
    if not isinstance(payload.get('observations'), list):
        raise ValueError('Unexpected FRED API response')
    return [[row['date'], float(row['value'])] for row in payload['observations']
            if row.get('value') not in (None, '', '.') and row['date'] >= '2000-01-01']


class EIATable(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.cell = None
        self.text = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        if tag == 'tr':
            self.row = []
        if tag in ('td', 'th') and self.row is not None:
            self.cell = []

    def handle_data(self, text):
        if not self.skip:
            self.text.append(text)
            if self.cell is not None:
                self.cell.append(text)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(' '.join(' '.join(self.cell).split()))
            self.cell = None
        if tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def parse_eia_html(text):
    parser = EIATable()
    parser.feed(text)
    combined = ' '.join(' '.join(parser.text).split())
    if not re.search(r'Table\s+5\.6\.?A', combined, re.I):
        raise ValueError('Unexpected EIA table identifier')
    if not re.search(r'Cents\s+per\s+Kilowatthour', combined, re.I):
        raise ValueError('Unexpected EIA electricity units')
    # The current/prior-year pairs are Residential, Commercial, Industrial, ...
    if not any(re.search(r'Residential.*Commercial.*Industrial.*Transportation', ' '.join(row), re.I) for row in parser.rows):
        raise ValueError('Unexpected EIA sector column order')
    period = re.search(r'by\s+State,?\s+(' + '|'.join(MONTHS) + r')\s+(20\d{2})\s+and\s+20\d{2}', combined, re.I)
    if not period:
        raise ValueError('Missing EIA observation month')
    name = period.group(1).capitalize()
    date = f'{int(period.group(2)):04d}-{MONTHS[name]:02d}-01'
    candidates = [row for row in parser.rows if row and row[0].strip() == 'Texas' and len(row) == 11]
    if len(candidates) != 1:
        raise ValueError('Expected one Texas row with current/prior-year sector pairs')
    value = candidates[0][5].replace(',', '').strip()
    if not re.fullmatch(r'\d+(\.\d+)?', value):
        raise ValueError('Missing or nonnumeric Texas industrial electricity price')
    return [[date, float(value)]]


def parse_eia_json(text):
    payload = json.loads(text)
    records = payload.get('response', {}).get('data', [])
    rows = []
    for item in records:
        if item.get('stateid') != 'TX' or item.get('sectorid') != 'IND':
            raise ValueError('Unexpected EIA state or customer sector')
        if item.get('price-units', '').lower() != 'cents per kilowatthour':
            raise ValueError('Unexpected EIA API units')
        rows.append([item['period'] + '-01', float(item['price'])])
    return rows


def validate_observations(key, rows, previous=None, today=None):
    today = today or dt.datetime.now(dt.timezone.utc).date()
    if not rows:
        raise ValueError('No usable source observations')
    ordered = sorted(rows, key=lambda row: row[0])
    dates = []
    low, high = BOUNDS[key]
    for date, value in ordered:
        parsed = dt.date.fromisoformat(date)
        if parsed.isoformat() != date or parsed > today:
            raise ValueError('Invalid or future observation date')
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError('Observation outside validation bounds')
        if key != 'treasury' and (parsed.day != 1 or value <= 0):
            raise ValueError('Invalid monthly source observation')
        dates.append(parsed)
    if len(set(dates)) != len(dates):
        raise ValueError('Duplicate observation dates')
    if previous and ordered[-1][0] < previous[-1][0]:
        raise ValueError('Source response is older than the cached observation')
    if key == 'production':
        if len(ordered) < 180 or ordered[0][0] != '2000-01-01':
            raise ValueError('Incomplete production history')
        for a, b in zip(dates, dates[1:]):
            if (b.year * 12 + b.month) - (a.year * 12 + a.month) != 1:
                raise ValueError('Gap in monthly production history')
        if previous and ordered[0][0] > previous[0][0]:
            raise ValueError('Production history was truncated')
    return ordered


def fetch_source(key):
    if key in SERIES:
        series = SERIES[key]
        api_key = os.getenv('FRED_API_KEY', '').strip()
        if api_key:
            query = urllib.parse.urlencode(dict(series_id=series, api_key=api_key, file_type='json', observation_start='2000-01-01'))
            return parse_fred_json(download('https://api.stlouisfed.org/fred/series/observations?' + query))
        return parse_fred_csv(download('https://fred.stlouisfed.org/graph/fredgraph.csv?id=' + series), series)
    api_key = os.getenv('EIA_API_KEY', '').strip()
    if api_key:
        query = urllib.parse.urlencode({'api_key': api_key, 'frequency': 'monthly', 'data[0]': 'price', 'facets[stateid][0]': 'TX', 'facets[sectorid][0]': 'IND', 'sort[0][column]': 'period', 'sort[0][direction]': 'desc', 'length': 24})
        return parse_eia_json(download('https://api.eia.gov/v2/electricity/retail-sales/data/?' + query))
    return parse_eia_html(download(EIA_PAGE))


def safe_error(exc):
    # Never expose response bodies, credentials, or request URLs in public cache/logs.
    if isinstance(exc, urllib.error.HTTPError):
        return f'HTTP {exc.code}; retained the last valid observations.'
    if isinstance(exc, (TimeoutError, urllib.error.URLError)):
        return 'Source connection failed; retained the last valid observations.'
    if isinstance(exc, ValueError):
        return 'Source validation failed; retained the last valid observations.'
    return 'Source refresh failed; retained the last valid observations.'


def refresh_state(old, fetcher=fetch_source, now=None):
    now = now or utc_now()
    today = dt.datetime.fromisoformat(now.replace('Z', '+00:00')).date()
    state = copy.deepcopy(old)
    state['last_attempt_at'] = now
    if os.getenv('GITHUB_ACTIONS') == 'true':
        state['schedule_configured'] = True
    errors = []
    def get_valid(key):
        return validate_observations(key, fetcher(key), old['sources'][key]['observations'], today)
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {executor.submit(get_valid, key): key for key in old['sources']}
        for future in as_completed(futures):
            key = futures[future]
            record = state['sources'][key]
            record['last_attempt_at'] = now
            try:
                incoming = future.result()
                # Keep electricity history when the public monthly table only returns one row.
                if key == 'electricity':
                    merged = {d: v for d, v in record['observations']}
                    merged.update({d: v for d, v in incoming})
                    incoming = sorted([d, v] for d, v in merged.items())
                record.update(observations=incoming, last_success_at=now, status='ok', last_error=None)
            except Exception as exc:
                record['status'] = 'error'
                record['last_error'] = safe_error(exc)
                errors.append(key)
    state['pipeline_status'] = 'degraded' if errors else 'ok'
    if not errors:
        state['last_complete_success_at'] = now
    return state, sorted(errors)


def atomic_json(path, state):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile('w', dir=path.parent, prefix='.refresh-', delete=False, encoding='utf-8') as handle:
            tmp_path = Path(handle.name)
            json.dump(state, handle, indent=2, allow_nan=False)
            handle.write('\n')
        tmp_path.replace(path)
    finally:
        if tmp_path and tmp_path.exists():
            tmp_path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ROOT / 'data/latest.json')
    args = parser.parse_args()
    old = json.loads(args.data.read_text())
    for key, record in old['sources'].items():
        validate_observations(key, record['observations'])
    state, errors = refresh_state(old)
    atomic_json(args.data, state)
    for key in errors:
        print(f'::warning title=Data refresh::{key}: {state["sources"][key]["last_error"]}')
    print(f'Refresh {state["pipeline_status"]}: {len(state["sources"]) - len(errors)}/4 sources checked successfully. Cache written atomically.')
    # Cached observations are a valid degraded outcome: publish a visible warning instead of losing the site.


if __name__ == '__main__':
    main()
