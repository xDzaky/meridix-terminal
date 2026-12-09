#!/usr/bin/env bash
# MERIDIX Phase 2 — 1-Command Pakaicloud Production Deploy (Standard TURBO 2 vCPU / 2 GB RAM)
set -euo pipefail

echo "==> [1/4] Pulling latest MERIDIX main branch..."
git pull --ff-only origin main

echo "==> [2/4] Verifying .env exists (never committed to Git)..."
if [[ ! -f ".env" ]]; then
  echo "ERROR: .env file missing. Copy .env.example to .env and fill production keys first."
  exit 1
fi

echo "==> [3/4] Building dashboard static assets..."
npm --prefix dashboard run build

echo "==> [4/4] Starting MERIDIX production containers..."
docker compose -f infra/docker-compose.prod.yml up -d --build

echo "==> Deployment complete! Checking local health..."
sleep 3
curl -fsS http://127.0.0.1:8000/api/v1/meridix/supabase/status && echo ""
curl -fsS http://127.0.0.1:8000/api/v1/meridix/guards/status && echo ""
