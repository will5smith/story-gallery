#!/bin/bash
PORT=8765
if ! lsof -iTCP:$PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
  nohup /usr/bin/python3 "$HOME/story-gallery/server.py" >/tmp/story-gallery.log 2>&1 &
  sleep 0.6
fi
open "http://127.0.0.1:$PORT"
