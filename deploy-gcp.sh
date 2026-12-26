#!/usr/bin/env bash
set -euo pipefail

# One-command redeploy script for Google Cloud Run (Starter Tier / Standard GCP)
# Usage: ./deploy-gcp.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PROJECT_ID="${PROJECT_ID:-$(gcloud config get project --quiet)}"
REGION="${REGION:-asia-southeast1}"
SERVICE_NAME="${SERVICE_NAME:-kabu-tsushinbo}"

echo "==> 1. Rebuilding ./vendor for Cloud Run Python 3.13 (linux x86_64)..."
rm -rf ./vendor
python3 -m pip install --target ./vendor -r requirements.txt \
  --platform manylinux2014_x86_64 --implementation cp \
  --python-version 3.13 --only-binary=:all: --quiet

echo "==> 2. Deploying ${SERVICE_NAME} to Cloud Run (${PROJECT_ID} / ${REGION})..."
CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud alpha run deploy "${SERVICE_NAME}" \
  --project="${PROJECT_ID}" \
  --source . --no-build --base-image=python313 --run-upload \
  --region="${REGION}" --allow-unauthenticated \
  --max=1 --no-cpu-boost \
  --update-env-vars="PYTHONPATH=./vendor:.,AUTH_REQUIRED=true" \
  --labels=managed-by=antigravity --quiet

echo "==> Done! Live URL:"
gcloud run services describe "${SERVICE_NAME}" \
  --project="${PROJECT_ID}" --region="${REGION}" \
  --format="value(status.url)" --quiet
