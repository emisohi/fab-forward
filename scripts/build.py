#!/usr/bin/env python3
"""Build one standalone HTML page with the last validated data embedded."""
import argparse
import datetime as dt
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from refresh import validate_observations


def embed(value):
    return json.dumps(value, separators=(',', ':'), allow_nan=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')


def build(data_path, template_path, output_path):
    state = json.loads(Path(data_path).read_text())
    for key, record in state['sources'].items():
        validate_observations(key, record['observations'])
    production = state['sources']['production']
    demand = dict(series='IPG3344S', source=production['source_url'], units=production['units'],
                  retrieved=production['last_success_at'] or production.get('snapshot_retrieved_on'),
                  observations=production['observations'])
    state['built_at'] = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    source = Path(template_path).read_text()
    for marker in ('__FAB_DATA_JSON__', '__DEMAND_DATA_JSON__'):
        if source.count(marker) != 1:
            raise ValueError('Template must contain each data marker exactly once')
    page = source.replace('__FAB_DATA_JSON__', embed(state)).replace('__DEMAND_DATA_JSON__', embed(demand))
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(page)
    return page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ROOT / 'data/latest.json')
    parser.add_argument('--template', type=Path, default=ROOT / 'site/template.html')
    parser.add_argument('--output', type=Path, default=ROOT / 'dist/index.html')
    args = parser.parse_args()
    build(args.data, args.template, args.output)
    print('Built', args.output.name)


if __name__ == '__main__':
    main()
