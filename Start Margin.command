#!/bin/zsh
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  echo 'Install the requirements first; see README.md.'
  exit 1
fi
if curl --silent --fail http://127.0.0.1:19483/api/books > /dev/null; then
  echo 'Margin is running. Open http://127.0.0.1:19483 in your browser.'
  exit 0
fi
echo 'Open http://127.0.0.1:19483 in your browser. Keep this window open while using Margin.'
.venv/bin/python resume_audio.py
