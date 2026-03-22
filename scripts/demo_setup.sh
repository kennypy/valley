#!/bin/bash
set -e

echo "==================================="
echo "  Valley Demo Setup"
echo "==================================="
echo ""

# Default demo credentials
DEMO_EMAIL="${DEMO_EMAIL:-demo@valley.local}"
DEMO_PASSWORD="${DEMO_PASSWORD:-valleydemo123}"

echo "Creating demo user..."
python scripts/create_user.py \
    --email "$DEMO_EMAIL" \
    --password "$DEMO_PASSWORD" \
    --admin \
    --key-name "demo-key"

echo ""
echo "==================================="
echo "  Demo Credentials"
echo "==================================="
echo ""
echo "  Email:    $DEMO_EMAIL"
echo "  Password: $DEMO_PASSWORD"
echo ""
echo "  Login at: https://localhost/login"
echo "==================================="
