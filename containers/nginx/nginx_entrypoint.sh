#!/bin/sh

CERT_DIR="/certificate"

# The HTTP->HTTPS redirect must not echo the Host header back (a forged Host
# would send the visitor to another TLS host). Use the configured address; if
# it is missing, localhost keeps a development stack usable instead of
# producing a broken Location.
REDIRECT_HOST="${SERVER_ADDRESS:-localhost}"
SERVER_HOST="${REDIRECT_HOST%:*}"

if [ ! -f "$CERT_DIR/nginx.key" ] || [ ! -f "$CERT_DIR/nginx.pem" ]; then
    echo "Creating self signed certificate for $SERVER_HOST..."
    case "$SERVER_HOST" in
        *[!0-9.]*) SAN="DNS:localhost,DNS:$SERVER_HOST,IP:127.0.0.1" ;;
        *)         SAN="DNS:localhost,IP:127.0.0.1,IP:$SERVER_HOST" ;;
    esac
    openssl req -x509 -newkey rsa:4096 -nodes \
        -keyout "$CERT_DIR/nginx.key" -out "$CERT_DIR/nginx.pem" \
        -days 3650 -subj "/CN=$SERVER_HOST" \
        -addext "subjectAltName=$SAN"
else
    echo "Skipping self signed certificate creation, files already exist."
fi

# HSTS is opt-in. With the generated self-signed certificate it would make a
# browser refuse the certificate warning and could lock the operator out, so it
# is only written when a real certificate is installed and HSTS_ENABLED=true.
if [ "$HSTS_ENABLED" = "true" ]; then
    HSTS_HEADER='add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;'
else
    HSTS_HEADER='# HSTS disabled (set HSTS_ENABLED=true when using a trusted certificate)'
fi

if [ "$HTTPS_REDIRECT_POLICY" = "never" ]; then
    echo "Copying /etc/nginx/virtualhost_noredirect.conf to /etc/nginx/conf.d/default.conf..."
    sed -e "s|__SERVER_ADDRESS__|$REDIRECT_HOST|g" -e "s|__HSTS_HEADER__|$HSTS_HEADER|g" \
        /etc/nginx/virtualhost_noredirect.conf.disabled > /etc/nginx/conf.d/default.conf
else
    echo "Copying /etc/nginx/virtualhost.conf to /etc/nginx/conf.d/default.conf..."
    sed -e "s|__SERVER_ADDRESS__|$REDIRECT_HOST|g" -e "s|__HSTS_HEADER__|$HSTS_HEADER|g" \
        /etc/nginx/virtualhost.conf.disabled > /etc/nginx/conf.d/default.conf
fi


exec "$@"