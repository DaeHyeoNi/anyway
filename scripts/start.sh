#!/bin/sh
set -e

# Dockerfile에서 설치한 운영 의존성을 그대로 사용한다.
echo "Running migrations..."
uv run --no-sync alembic upgrade head

echo "Starting server..."
exec uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port 8080
