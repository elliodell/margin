"""Install this Mac's two private Margin login services (does not sign in)."""
from pathlib import Path
import plistlib
import argparse

ROOT = Path(__file__).resolve().parent
NETWORK = ROOT / 'data' / 'private-network'

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection', action='store_true', help='Also install the userspace Tailscale service')
    args = parser.parse_args()
    agents = Path.home() / 'Library' / 'LaunchAgents'
    agents.mkdir(parents=True, exist_ok=True)
    NETWORK.mkdir(parents=True, exist_ok=True)
    NETWORK.chmod(0o700)
    logs = ROOT / 'data' / 'logs'
    logs.mkdir(exist_ok=True)
    commands = {
        'local.margin.server': [str(ROOT / '.venv' / 'bin' / 'python'), str(ROOT / 'resume_audio.py')],
    }
    if args.connection:
        commands['local.margin.connection'] = [str(NETWORK / 'bin' / 'tailscaled'),
                                    '--tun=userspace-networking',
                                    '--statedir='+str(NETWORK),
                                    '--socket='+str(NETWORK / 'tailscaled.sock')]
    for label, command in commands.items():
        if not Path(command[0]).exists():
            raise SystemExit('Missing program: ' + command[0])
        config = dict(Label=label, ProgramArguments=command, WorkingDirectory=str(ROOT),
                      RunAtLoad=True, KeepAlive=True, ThrottleInterval=10, Umask=0o077,
                      EnvironmentVariables={'PATH': '/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin'},
                      StandardOutPath=str(logs / (label+'.log')),
                      StandardErrorPath=str(logs / (label+'.log')))
        path = agents / (label+'.plist')
        with path.open('wb') as f:
            plistlib.dump(config, f)
        path.chmod(0o600)
        print(path)

if __name__ == '__main__':
    main()
