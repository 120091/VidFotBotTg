#!/usr/bin/env sh
set -eu

cd "$(dirname "$0")"

if [ ! -f .env ]; then
  echo "Missing .env. Copy .env.example to .env and fill in bot tokens and ADMIN_IDS." >&2
  exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is not installed. Install Docker Engine and the Docker Compose plugin first." >&2
  exit 1
fi

# Keep the previous code running if the new image fails to build. On successful build,
# Compose replaces the running container; Telegram polling can pause briefly during this step.
docker compose build
docker compose up -d

echo "NEXORA main and Pay are running. View logs with: docker compose logs -f nexora nexora-pay"
