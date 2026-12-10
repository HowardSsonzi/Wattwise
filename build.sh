#!/usr/bin/env bash
set -o errexit

if [[ -n "${VERCEL:-}" || -n "${VERCEL_ENV:-}" ]]; then
    echo "build.sh is the legacy Render build and must not be used on Vercel." >&2
    exit 1
fi

python -m pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --noinput
