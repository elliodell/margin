#!/bin/zsh
# Start Margin. The first run also installs what it needs into .venv.
cd "${0:A:h}"
url=http://127.0.0.1:19483
show() { [[ -n $MARGIN_NO_BROWSER ]] || open $url }

if curl --silent --fail $url/api/books > /dev/null; then
  echo "Margin is already running at $url"
  show
  exit 0
fi

if ! .venv/bin/python -c 'import fastapi, kokoro' 2> /dev/null; then
  for tool in python3.11 ffmpeg; do
    if ! command -v $tool > /dev/null; then
      echo "Margin needs $tool. Install it with: brew install python@3.11 ffmpeg"
      exit 1
    fi
  done
  echo 'Setting up Margin. This happens once and takes a few minutes.'
  python3.11 -m venv .venv && .venv/bin/python -m pip install --quiet -r requirements.txt || {
    echo 'Setup did not finish. Check your connection and start Margin again.'
    exit 1
  }
fi

echo "Margin is at $url. Keep this window open; Control-C stops it."
( until curl --silent --fail $url/api/books > /dev/null; do sleep 1; done; show ) &
exec .venv/bin/python resume_audio.py
