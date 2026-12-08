"""Open Margin on your own phone over Tailscale, in one step.

    .venv/bin/python configure_phone.py          # turn private phone access on
    .venv/bin/python configure_phone.py --off    # turn it off again

Turning it on starts Tailscale Serve for Margin's local port (private to your
tailnet, never the public internet) and records the one address and account
that may use it. It is safe to run again, for example after renaming the Mac.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent
NETWORK = ROOT / 'data' / 'private-network'
ACCESS = ROOT / 'data' / 'phone-access.json'
PORT = 19483
INSTALL = 'Install Tailscale from https://tailscale.com/download, sign in, then run this again.'


def tailscale():
    """The Tailscale command line, wherever this computer keeps it."""
    if (NETWORK / 'tailscaled.sock').exists():
        return [str(NETWORK / 'bin' / 'tailscale'), '--socket=' + str(NETWORK / 'tailscaled.sock')]
    for candidate in (shutil.which('tailscale'), '/Applications/Tailscale.app/Contents/MacOS/Tailscale',
                      '/opt/homebrew/bin/tailscale', '/usr/local/bin/tailscale', '/usr/bin/tailscale'):
        if candidate and Path(candidate).exists():
            return [candidate]
    raise SystemExit('Tailscale is not installed. ' + INSTALL)


def run(command, capture=True, timeout=30):
    return subprocess.run(command, env={**os.environ, 'TAILSCALE_BE_CLI': '1'}, text=True,
                          capture_output=capture, timeout=timeout)


def identity(command):
    """This computer's private HTTPS name and the signed-in account."""
    try:
        result = run(command + ['status', '--json'])
        status = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise SystemExit('Tailscale is not running. Open Tailscale, sign in, then run this again.')
    if status.get('BackendState') != 'Running':
        raise SystemExit('Finish signing in to Tailscale on this computer, then run this again.')
    device = status.get('Self') or {}
    host = device.get('DNSName', '').rstrip('.').lower()
    login = (status.get('User') or {}).get(str(device.get('UserID')), {}).get('LoginName')
    if not re.fullmatch(r'[a-z0-9-]+\.[a-z0-9-]+\.ts\.net', host) or not login:
        raise SystemExit('Tailscale has not given this computer a private address yet. '
                         'Turn on MagicDNS and HTTPS certificates at https://login.tailscale.com/admin/dns, then run this again.')
    return host, login


def serve(command):
    """Proxy https://<this computer>.ts.net to the loopback server, tailnet only."""
    try:
        # Not captured: if Serve or HTTPS is not enabled for the tailnet yet,
        # Tailscale prints the link that enables it and waits for you.
        result = run(command + ['serve', '--bg', '--https=443', f'http://127.0.0.1:{PORT}'], capture=False, timeout=600)
    except subprocess.TimeoutExpired:
        raise SystemExit('Tailscale Serve was not enabled in time. Open the link above, then run this again.')
    except OSError:
        raise SystemExit('Could not run Tailscale. ' + INSTALL)
    if result.returncode:
        raise SystemExit('Tailscale Serve could not start. Follow the message above, then run this again.')


def record(host, login):
    ACCESS.parent.mkdir(exist_ok=True)
    temp = ACCESS.with_suffix('.tmp')
    temp.write_text(json.dumps({'host': host, 'login': login}, indent=2) + '\n')
    temp.chmod(0o600)
    temp.replace(ACCESS)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Open Margin on your own phone over Tailscale.')
    parser.add_argument('--off', action='store_true', help='turn private phone access off')
    parser.add_argument('--no-serve', action='store_true', help='only record the address; you manage Tailscale Serve yourself')
    args = parser.parse_args(argv)
    command = tailscale()
    if args.off:
        ACCESS.unlink(missing_ok=True)
        if not args.no_serve:
            run(command + ['serve', '--https=443', 'off'], capture=False)
        print('Phone access is off. Margin answers only on this computer.')
        return
    host, login = identity(command)
    if not args.no_serve:
        serve(command)
    record(host, login)
    print()
    print('Margin is ready on your phone: https://' + host)
    print('1. Install Tailscale on the phone and sign in with the same account.')
    print('2. Keep Margin running on this computer, then open the address above.')
    print('Only your account on your tailnet can open it; it is not on the public internet.')


if __name__ == '__main__':
    main()
