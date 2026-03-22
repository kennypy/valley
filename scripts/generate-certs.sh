#!/bin/bash
set -e

CERT_DIR="$(cd "$(dirname "$0")/.." && pwd)/nginx/ssl"

mkdir -p "$CERT_DIR"

if [ -f "$CERT_DIR/cert.pem" ] && [ -f "$CERT_DIR/key.pem" ]; then
    echo "Certificates already exist in $CERT_DIR"
    echo "To regenerate, delete them first:"
    echo "  rm $CERT_DIR/cert.pem $CERT_DIR/key.pem"
    exit 0
fi

echo "Generating self-signed TLS certificate for demo/staging..."

openssl req -x509 -newkey rsa:4096 \
    -keyout "$CERT_DIR/key.pem" \
    -out "$CERT_DIR/cert.pem" \
    -days 365 \
    -nodes \
    -subj "/C=US/ST=Local/L=Local/O=Valley/CN=localhost" \
    -addext "subjectAltName=DNS:localhost,DNS:*.localhost,IP:127.0.0.1"

echo ""
echo "Certificates generated:"
echo "  $CERT_DIR/cert.pem"
echo "  $CERT_DIR/key.pem"
echo ""
echo "For production, replace these with real certificates from Let's Encrypt:"
echo "  certbot certonly --standalone -d yourdomain.com"
echo "  cp /etc/letsencrypt/live/yourdomain.com/fullchain.pem $CERT_DIR/cert.pem"
echo "  cp /etc/letsencrypt/live/yourdomain.com/privkey.pem $CERT_DIR/key.pem"
