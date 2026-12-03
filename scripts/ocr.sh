#!/usr/bin/env bash
# Optional OCR worker: Tesseract with Italian + English.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
docker compose -f "$ROOT/compose/ocr.yml" up -d --build
docker exec groundwork-ocr tesseract --version | head -1
echo "OCR ready: set KN_OCR_CONTAINER=groundwork-ocr (default in this repo)."
