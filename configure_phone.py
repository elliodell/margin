"""Authorize the Mac owner's private Tailscale address for Margin."""
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent
NETWORK = ROOT / 'data' / 'private-network'

def main():
    try:
        if (NETWORK / 'tailscaled.sock').exists():
            command = [str(NETWORK / 'bin' / 'tailscale'), '--socket='+str(NETWORK / 'tailscaled.sock')]
        else:
            command = ['/Applications/Tailscale.app/Contents/MacOS/Tailscale']
        result = subprocess.run(command + ['status', '--json'],
                                env={**os.environ, 'TAILSCALE_BE_CLI': '1'},
                                text=True, capture_output=True, timeout=20, check=True)
        status = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise SystemExit('Start the Margin private connection and finish Tailscale sign-in first.')
    if status.get('BackendState') != 'Running':
        raise SystemExit('Finish signing into Tailscale on this Mac, then run this again.')
    device = status.get('Self') or {}
    host = device.get('DNSName', '').rstrip('.').lower()
    profile = status.get('User', {}).get(str(device.get('UserID')), {})
    login = profile.get('LoginName')
    if not re.fullmatch(r'[a-z0-9-]+\.[a-z0-9-]+\.ts\.net', host) or not login:
        raise SystemExit('Tailscale has not supplied this Mac’s private address and account yet.')
    path = ROOT / 'data' / 'phone-access.json'
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps({'host': host, 'login': login}, indent=2)+'\n')
    temp.chmod(0o600)
    temp.replace(path)
    print('Margin phone address: https://' + host)
    print('Only devices signed into the same Tailscale account can open this library.')

if __name__ == '__main__':
    main()
