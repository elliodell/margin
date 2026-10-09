"""Generate the silent playback lead-in locally; no recordings are distributed."""
import argparse
from pathlib import Path
import wave


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--output', type=Path,
        default=Path(__file__).resolve().parents[1] / 'dist' / 'start-listening.wav',
        help='Destination WAV (default: dist/start-listening.wav)',
    )
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(args.output), 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(b'\x00\x00' * 320)
    print(args.output)


if __name__ == '__main__':
    main()
