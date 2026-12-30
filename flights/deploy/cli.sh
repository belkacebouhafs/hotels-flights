#!/bin/sh
set -eu
cd /opt/flights
exec runuser -u embarq -- .venv/bin/python manage.py "$@"
