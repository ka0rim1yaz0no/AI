#!/usr/bin/env python3
"""Activate issued AliExpress Affiliate credentials in the Hostinger terminal."""

import getpass
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
import warnings


CONFIG = Path('/etc/aissistly/app.env')
SETTINGS = ('ALIEXPRESS_APP_KEY', 'ALIEXPRESS_APP_SECRET', 'ALIEXPRESS_TRACKING_ID')
ASSIGNMENT = re.compile(rb'^\s*(?:export\s+)?(' + b'|'.join(key.encode() for key in SETTINGS) + rb')\s*=')
SERVER = '/opt/aissistly/current/server'
PYTHON = '/opt/aissistly/runtime/app/bin/python'


def updated_config(original, credentials):
    retained = b''.join(line for line in original.splitlines(keepends=True) if not ASSIGNMENT.match(line))
    if retained and not retained.endswith(b'\n'):
        retained += b'\n'
    for key in SETTINGS:
        value = credentials[key]
        if not value or not value.isprintable() or value != value.strip():
            raise ValueError('Each field needs its issued single-line value.')
        quoted = value.replace('\\', '\\\\').replace('"', '\\"')
        retained += f'{key}="{quoted}"\n'.encode('utf-8')
    return retained


def write_config(path, data):
    descriptor, filename = tempfile.mkstemp(dir=path.parent, prefix='.affiliate-')
    staged = Path(filename)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def provider_ready(credentials):
    check = ('from affiliate_price_search import search_aliexpress\n'
             'result = search_aliexpress("makeup wipes", timeout=16)\n'
             'raise SystemExit(0 if result["status"] == "results" and result["rows"] else 1)')
    result = subprocess.run([PYTHON, '-B', '-c', check], cwd=SERVER, env=credentials,
                            user='aissistly', group='aissistly', extra_groups=[], timeout=22,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return result.returncode == 0


def restart_and_check():
    if subprocess.run(['systemctl', 'restart', 'aissistly'], timeout=100).returncode:
        return False
    for _ in range(15):
        try:
            with urlopen('http://127.0.0.1:8786/api/status', timeout=2) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(1)
    return False


def activate(path, credentials):
    original = path.read_bytes()
    updated = updated_config(original, credentials)
    if not provider_ready(credentials):
        print('AliExpress did not return priced listings for the signed makeup wipes search. No settings changed.')
        return False
    if path.read_bytes() != original:
        print('The service configuration changed during validation. Retry with the current configuration.')
        return False
    try:
        write_config(path, updated)
        if restart_and_check():
            print('AliExpress returned priced listings. AI/SSISTLY is healthy. Refresh the marketplace table.')
            return True
    except (KeyboardInterrupt, OSError, subprocess.SubprocessError):
        pass
    if path.read_bytes() == updated:
        write_config(path, original)
        print('Previous settings restored.')
        if not restart_and_check():
            print('Check the aissistly service in the Hostinger terminal.')
    else:
        print('Configuration changed during the update. Inspect the service from the Hostinger terminal.')
    return False


def main():
    if not hasattr(os, 'geteuid') or os.geteuid() != 0 or not sys.stdin.isatty():
        print('Run this helper from the root terminal on the existing AI/SSISTLY VPS.')
        return 1
    if CONFIG.is_symlink() or not CONFIG.is_file():
        print('The expected service configuration file could not be opened.')
        return 1
    print('Enter the issued Affiliate credentials. All three inputs are hidden.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            values = dict(zip(SETTINGS, (getpass.getpass(label + ': ') for label in
                                        ('Affiliate app key', 'Affiliate app secret', 'Publisher tracking ID'))))
        # Lock the directory because replacing app.env changes its inode.
        import fcntl
        directory = os.open(CONFIG.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            return 0 if activate(CONFIG, values) else 1
        finally:
            os.close(directory)
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print('\nCredential entry cancelled.')
    except (ValueError, OSError, subprocess.SubprocessError):
        print('Setup could not finish. Check the issued fields and the VPS service status.')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
