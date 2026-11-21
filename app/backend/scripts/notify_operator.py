"""Systemd failure hook; routes a minimal HTTPS alert to the assigned operator."""
import argparse
from datetime import datetime, timezone
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('service')
    arguments = parser.parse_args(argv)
    try:
        url = os.environ['ALERT_WEBHOOK_URL']
        recipient = os.environ['ALERT_RECIPIENT'].strip()
        if urlsplit(url).scheme != 'https' or not recipient:
            raise ValueError('HTTPS and an assigned recipient are required')
        data = {'service': arguments.service, 'recipient': recipient, 'severity': 'critical',
                'occurred_at': datetime.now(timezone.utc).isoformat(),
                'message': 'Choukai operations check failed; inspect the service journal'}
        request = Request(url, data=json.dumps(data).encode('utf-8'),
                          headers={'Content-Type': 'application/json'}, method='POST')
        with urlopen(request, timeout=10) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError('Alert rejected')
        print('Operator alert delivered')
        return 0
    except Exception:
        print('Operator alert delivery failed; check the independent monitoring channel')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
