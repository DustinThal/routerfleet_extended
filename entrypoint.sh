#!/bin/bash
PRODUCTION_SETTINGS_FILE="/app/routerfleet/production_settings.py"

set -e

if [[ "$COMPOSE_VERSION" != "08a" ]]; then
    echo "ERROR: Please upgrade your docker compose file. Exiting."
    exit 1
fi

if [ -z "$SERVER_ADDRESS" ]; then
    echo "SERVER_ADDRESS environment variable is not set. Exiting."
    exit 1
fi

if [[ "${DATABASE_ENGINE,,}" == "sqlite" ]]; then
    if [[ "$COMPOSE_TYPE" != "no-postgres" ]]; then
        echo "ERROR: Please use 'docker-compose-no-postgres.yml' when using sqlite as DATABASE_ENGINE. Exiting."
        exit 1
    fi
    DATABASES_CONFIG="DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': '/var/lib/routerfleet_sqlite/routerfleet-db.sqlite3',
        }
    }"
elif [[ "${DATABASE_ENGINE,,}" == "postgres" ]]; then
    if [ -n "$POSTGRES_HOST" ]; then
      if [[ "$COMPOSE_TYPE" != "no-postgres" ]]; then
          echo "ERROR: When using a remote PostgreSQL server, please use 'docker-compose-no-postgres.yml'. Exiting."
          exit 1
      fi
      if [ -z "$POSTGRES_PORT" ]; then
          POSTGRES_PORT="5432"
      fi
    else
        if [[ "$COMPOSE_TYPE" != "with-postgres" ]]; then
            echo "ERROR: Local postgres is selected. Please use 'docker-compose.yml'. Exiting."
            exit 1
        fi
        POSTGRES_HOST="routerfleet-postgres"
        POSTGRES_PORT="5432"
    fi

    if [ -z "$POSTGRES_DB" ] || [ -z "$POSTGRES_USER" ] || [ -z "$POSTGRES_PASSWORD" ]; then
        echo "POSTGRES_DB, POSTGRES_USER, or POSTGRES_PASSWORD environment variable is not set. Exiting."
        exit 1
    fi
    DATABASES_CONFIG="DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': '$POSTGRES_DB',
            'USER': '$POSTGRES_USER',
            'PASSWORD': '$POSTGRES_PASSWORD',
            'HOST': '$POSTGRES_HOST',
            'PORT': '$POSTGRES_PORT',
        }
    }"
else
    echo "Unsupported DATABASE_ENGINE. Exiting."
    exit 1
fi

DEBUG_VALUE="False"
if [[ "${DEBUG_MODE,,}" == "true" ]]; then
    DEBUG_VALUE="True"
fi

# The secret key is a key, not a random value that may change: every restart
# with a new one invalidates sessions, password-reset and CSRF tokens. It is
# persisted next to the encryption key. If the file cannot be read or created,
# the container stops instead of running with a throwaway key.
mkdir -p /app_secrets
SECRET_KEY_FILE="/app_secrets/secret_key"
if [ ! -s "$SECRET_KEY_FILE" ]; then
    if ! python -c "import secrets; print(secrets.token_urlsafe(64))" > "$SECRET_KEY_FILE.tmp"; then
        echo "ERROR: Could not create $SECRET_KEY_FILE. Exiting."
        rm -f "$SECRET_KEY_FILE.tmp"
        exit 1
    fi
    mv "$SECRET_KEY_FILE.tmp" "$SECRET_KEY_FILE"
    chmod 600 "$SECRET_KEY_FILE"
fi
SECRET_KEY_VALUE=$(tr -d '\r\n' < "$SECRET_KEY_FILE")
if [ -z "$SECRET_KEY_VALUE" ]; then
    echo "ERROR: $SECRET_KEY_FILE is empty or unreadable. Exiting."
    exit 1
fi

# A one-time token for /accounts/create_first_user/. Without it the first
# administrator could be created by whoever reaches a fresh installation
# first. The token is printed once, when the file is created.
SETUP_TOKEN_FILE="/app_secrets/setup_token"
if [ ! -s "$SETUP_TOKEN_FILE" ]; then
    if ! cat /proc/sys/kernel/random/uuid > "$SETUP_TOKEN_FILE"; then
        echo "ERROR: Could not create $SETUP_TOKEN_FILE. Exiting."
        exit 1
    fi
    chmod 600 "$SETUP_TOKEN_FILE"
    echo "Setup token for the first administrator (not needed afterwards): $(cat "$SETUP_TOKEN_FILE")"
fi

# Shared secret between the scheduler container and the application. The cron
# endpoints are not reachable through nginx, but the secret means that a
# published application port or another container on the network is not enough
# to trigger backups, commands or message delivery.
CRON_SECRET_FILE="/app_secrets/cron_secret"
if [ ! -s "$CRON_SECRET_FILE" ]; then
    if ! cat /proc/sys/kernel/random/uuid > "$CRON_SECRET_FILE"; then
        echo "ERROR: Could not create $CRON_SECRET_FILE. Exiting."
        exit 1
    fi
    chmod 600 "$CRON_SECRET_FILE"
fi
CRON_SECRET_VALUE=$(tr -d '\r\n' < "$CRON_SECRET_FILE")
if [ -z "$CRON_SECRET_VALUE" ]; then
    echo "ERROR: $CRON_SECRET_FILE is empty or unreadable. Exiting."
    exit 1
fi

SERVER_HOSTNAME=$(echo $SERVER_ADDRESS | cut -d ':' -f 1)

cat > $PRODUCTION_SETTINGS_FILE <<EOL
DEBUG = $DEBUG_VALUE
# localhost and 127.0.0.1 are the machine the application itself runs on, and a
# browser keeps them apart: an installation reached as https://localhost and the
# same one reached as https://127.0.0.1 are two different hosts to it. Both are
# always allowed, and the address the installation is used at comes on top -
# otherwise only the one written in SERVER_ADDRESS answers and the other one is
# refused with 400, which reads like the application being down.
ALLOWED_HOSTS = ['routerfleet', 'localhost', '127.0.0.1', '[::1]', '$SERVER_HOSTNAME']
CSRF_TRUSTED_ORIGINS = ['http://routerfleet', 'https://$SERVER_ADDRESS', 'http://$SERVER_ADDRESS', 'https://localhost', 'http://localhost', 'https://127.0.0.1', 'http://127.0.0.1']
SECRET_KEY = '$SECRET_KEY_VALUE'
SETUP_TOKEN_FILE = '$SETUP_TOKEN_FILE'
CRON_SECRET = '$CRON_SECRET_VALUE'
$DATABASES_CONFIG
EOL

if [ -n "$TZ" ]; then
    echo "TIME_ZONE = '$TZ'" >> $PRODUCTION_SETTINGS_FILE
fi

if [ ! -f /app_secrets/monitoring_key ]; then
    cat /proc/sys/kernel/random/uuid > /app_secrets/monitoring_key
fi
echo "MONITORING_KEY = '$(cat /app_secrets/monitoring_key)'" >> $PRODUCTION_SETTINGS_FILE

if [ ! -f /app_secrets/encryption_key ]; then
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" > /app_secrets/encryption_key
fi
echo "ENCRYPTION_KEY = '$(cat /app_secrets/encryption_key)'" >> $PRODUCTION_SETTINGS_FILE


sed -i "/^    path('admin\/', admin.site.urls),/s/^    /    # /" /app/routerfleet/urls.py

exec "$@"
