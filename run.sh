#!/usr/bin/env bash
# Starts the application at http://localhost:$PORT and stays in the foreground.
# Installs what is missing into .venv (inside this folder) and keeps all data in $DATA_DIR.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-$here/data}"
mkdir -p "$DATA_DIR"
DATA_DIR="$(cd "$DATA_DIR" && pwd)"
export DATA_DIR
PORT="${PORT:-8000}"

cd "$here"
unset PYTHONHOME PYTHONPATH GUNICORN_CMD_ARGS
export DJANGO_SETTINGS_MODULE=workshop.settings

python=.venv/bin/python
stamp="$(python3 --version) $(uname -m) $(cksum < requirements.txt)"
if [ "$(cat .venv/ready 2>/dev/null)" != "$stamp" ] ||
   ! "$python" -c 'import django, fpdf, gunicorn, linkify_it, markdown_it, segno, whitenoise' 2>/dev/null; then
    echo "Installing packages (only needed the first time) ..."
    rm -rf .venv
    python3 -m venv .venv
    "$python" -m pip install --quiet --disable-pip-version-check -r requirements.txt
    echo "$stamp" > .venv/ready
fi

"$python" manage.py migrate --noinput --verbosity 0
find "$DATA_DIR/uploads" -mindepth 1 -delete  # what an interrupted upload left behind

# One socket for IPv4 and IPv6, because "localhost" can mean either.
bind="0.0.0.0:$PORT"
if "$python" -c 'import socket; s = socket.socket(socket.AF_INET6); s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0); s.bind(("::", 0))' 2>/dev/null &&
   [ "$(cat /proc/sys/net/ipv6/bindv6only 2>/dev/null || echo 0)" = 0 ]; then
    bind="[::]:$PORT"
fi

echo "Starting at http://localhost:$PORT (data in $DATA_DIR)"
exec "$python" -m gunicorn workshop.wsgi --bind "$bind" --worker-class gthread \
    --workers 3 --threads 8 --timeout 120 --graceful-timeout 10 --log-level warning \
    --forwarded-allow-ips "127.0.0.1,::1,::ffff:127.0.0.1"
