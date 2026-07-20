#!/bin/sh
set -e

echo "=== ldconfig -p output (searching for zbar) ==="
ldconfig -p | grep zbar || true

echo "=== ctypes.util.find_library('zbar') result ==="
python -c "import ctypes.util; print(ctypes.util.find_library('zbar'))"

echo "=== Starting gunicorn ==="
exec gunicorn app:application --bind 0.0.0.0:${PORT:-8000}
