#!/usr/bin/env python3
"""Read-only AM countOnly probe. Reuses parent .env and config.json."""
import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent.parent


def utc(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def origin(url):
    p = urlsplit(url)
    if p.scheme != 'https' or not p.hostname or p.username or p.password:
        raise ValueError('Invalid HTTPS URL')
    return p.hostname.lower(), p.port or 443


def minute(value):
    if value == '24:00':
        return 1440
    if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value):
        raise argparse.ArgumentTypeError('Use HH:MM (24:00 allowed)')
    h, m = map(int, value.split(':'))
    return h * 60 + m


def safe_code(value):
    if isinstance(value, (str, int)) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', str(value)):
        return str(value)
    return 'N/A'


def wait_seconds(response, fallback):
    raw = response.headers.get('Retry-After', '')
    try:
        return max(fallback, float(raw))
    except ValueError:
        try:
            return max(fallback, (parsedate_to_datetime(raw) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return fallback


def fetch(session, url, params, config):
    retries = int(config['max_retries'])
    for attempt in range(retries + 1):
        time.sleep(float(config['request_interval']))
        try:
            r = session.get(url, params=params, timeout=config['timeout'],
                            verify=config['verify_ssl'], allow_redirects=False)
        except requests.exceptions.SSLError:
            raise RuntimeError('SSL verification failed') from None
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            if attempt == retries:
                raise RuntimeError(type(exc).__name__) from None
            delay = float(config['retry_wait'])
            print(f'Network error: {type(exc).__name__}; retry after {delay:g}s', flush=True)
        else:
            print(f'HTTP Status: {r.status_code}', flush=True)
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError:
                    raise RuntimeError('Invalid JSON response') from None
            if r.status_code not in {408, 429, 500, 502, 503, 504, 599} or attempt == retries:
                try:
                    err = r.json().get('error', {})
                    print('Error Code:', safe_code(err.get('code')))
                    print('Error Number:', safe_code(err.get('number')))
                    inner = err.get('innererror') or {}
                    print('Inner Code:', safe_code(inner.get('code')))
                except (ValueError, AttributeError, TypeError):
                    print('Error response: unavailable or non-JSON')
                print('Trace ID:', safe_code(r.headers.get('x-trace-id')))
                raise RuntimeError(f'HTTP {r.status_code}')
            delay = wait_seconds(r, float(config['retry_wait']))
            print(f'Retry {attempt + 1}/{retries} after {delay:g}s', flush=True)
        time.sleep(delay)
    raise RuntimeError('Retry limit exceeded')


def count_fields(data, prefix='', depth=0):
    """Only expose numeric count/progress fields, never raw events or links."""
    out = {}
    if depth > 4 or not isinstance(data, dict):
        return out
    for key, val in data.items():
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', key):
            continue
        path = prefix + key
        if 'count' in key.lower() or key.lower() in {'progressrate', 'total', 'numberofrecords'}:
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                out[path] = val
            elif isinstance(val, str) and re.fullmatch(r'[0-9]{1,20}(?:\.[0-9]{1,8})?', val):
                out[path] = val
        if key.lower() in {'data', 'result', 'summary', 'items'}:
            if isinstance(val, dict):
                out.update(count_fields(val, path + '.', depth + 1))
            elif isinstance(val, list) and len(val) == 1 and isinstance(val[0], dict):
                out.update(count_fields(val[0], path + '[0].', depth + 1))
    return out


def main():
    parser = argparse.ArgumentParser(description='AM countOnly API test (no report or Teams send)')
    parser.add_argument('--date', type=date.fromisoformat, help='Report reference date; query previous day')
    parser.add_argument('--start', type=minute, default=0, help='Start on target day (HH:MM)')
    parser.add_argument('--end', type=minute, default=1440, help='End on target day (HH:MM, 24:00 allowed)')
    args = parser.parse_args()
    if args.start >= args.end:
        parser.error('--start must be before --end')
    load_dotenv(BASE / '.env')
    with (BASE / 'config.json').open(encoding='utf-8-sig') as f:
        config = json.load(f)
    tz = ZoneInfo(config['timezone'])
    ref = args.date or datetime.now(tz).date()
    midnight = datetime.combine(ref - timedelta(days=1), datetime.min.time(), tzinfo=tz)
    start, end = midnight + timedelta(minutes=args.start), midnight + timedelta(minutes=args.end)
    if end > datetime.now(tz):
        raise ValueError('Query period has not ended')
    token = (os.getenv('VISION_ONE_API_TOKEN') or os.getenv('VISION_ONE_API_KEY') or '').strip()
    if not token or token.lower().startswith('bearer '):
        raise ValueError('Set raw API token in parent .env')
    url = os.environ['VISION_ONE_BASE_URL'].strip().rstrip('/') + config['endpoint']
    trusted = origin(url)
    params = {'startDateTime': utc(start), 'endDateTime': utc(end), 'mode': 'countOnly'}
    print('=== AM countOnly TEST ===')
    print('Start (KST):', start.isoformat())
    print('End   (KST):', end.isoformat())
    print('Start (UTC):', params['startDateTime'])
    print('End   (UTC):', params['endDateTime'])
    print('Query:', config['queries']['am'])
    print('Mode: countOnly')
    if config['verify_ssl'] is False:
        print('WARNING: TLS verification disabled (inherited from parent config).')
    current, seen, page = url, set(), 0
    with requests.Session() as session:
        session.headers.update({'Authorization': f'Bearer {token}', 'Accept': 'application/json',
                                'TMV1-Query': config['queries']['am']})
        while current:
            if origin(current) != trusted or current in seen:
                raise RuntimeError('Untrusted or repeated pagination link')
            seen.add(current)
            page += 1
            if page > int(config.get('max_pages', 10000)):
                raise RuntimeError('Pagination safety limit exceeded')
            print(f'--- Response {page} ---', flush=True)
            data = fetch(session, current, params, config)
            if not isinstance(data, dict):
                raise RuntimeError('Unexpected response type; count schema not confirmed')
            print('Response Keys:', list(data.keys()))
            print('Numeric Count Fields:', json.dumps(count_fields(data), ensure_ascii=False))
            if isinstance(data.get('items'), list):
                print('Items Length:', len(data['items']))
            link = data.get('nextLink')
            print('Next Link Exists:', bool(link), flush=True)
            if link and not isinstance(link, str):
                raise RuntimeError('Invalid pagination link')
            current = urljoin(current, link) if link else None
            params = None
    print('=== TEST END ===')
    print('Responses:', page)
    print('Compare the returned count fields with SWP console; no automatic summation.')
    if data.get('progressRate') is not None and str(data['progressRate']) not in {'100', '100.0'}:
        print('WARNING: search ended before progressRate=100; do not use as final count.')
        return 1
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, ValueError, KeyError, OSError, requests.exceptions.RequestException) as exc:
        # Request exception text can contain the URL or pagination token.
        print('[TEST FAILED]', str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
