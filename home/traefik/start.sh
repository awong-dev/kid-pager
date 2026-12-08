#!/bin/sh
# Entry point of the stack's Traefik (docker-compose.with-tls-termination.yml): turns pager.env and
# the PAGER_* ports into Traefik's static configuration. The routes are in dynamic.yml.
set -eu

case "${TLS_MODE:-}" in
letsencrypt | external | selfsigned) ;;
*)
    echo "start.sh: TLS_MODE=${TLS_MODE:-} is not one this Traefik serves: letsencrypt, external or selfsigned (pager.env)" >&2
    exit 1
    ;;
esac

# PAGER_PATH as `init` reads it for the relay: /kid-pager when unset, and "/" (the root) becomes "".
PAGER_PATH="${PAGER_PATH:-/kid-pager}"
export PAGER_PATH="${PAGER_PATH%/}"

# Traefik reads a certificate file only when it loads dynamic.yml, and loads it again when the
# file changes: the hourly touch is what picks up a renewed selfsigned or external certificate.
mkdir -p /run/traefik
cp /etc/traefik/dynamic.yml /run/traefik/dynamic.yml
(while sleep 3600; do touch /run/traefik/dynamic.yml; done) &

set -- \
    --providers.file.directory=/run/traefik \
    --entrypoints.web.address=:80 \
    --entrypoints.web.http.redirections.entrypoint.to=":$PAGER_WEB_PORT" \
    --entrypoints.web.http.redirections.entrypoint.scheme=https \
    --entrypoints.websecure.address=:443 \
    --entrypoints.mqtt.address=:8883 \
    --global.checknewversion=false \
    --global.sendanonymoususage=false

if [ "$TLS_MODE" = letsencrypt ]; then
    # RSA 2048, like the stack's own certificates.
    set -- "$@" \
        --certificatesresolvers.letsencrypt.acme.storage=/data/certs/acme/acme.json \
        --certificatesresolvers.letsencrypt.acme.keytype=RSA2048
    [ -z "${LETSENCRYPT_EMAIL:-}" ] ||
        set -- "$@" --certificatesresolvers.letsencrypt.acme.email="$LETSENCRYPT_EMAIL"
    # Let's Encrypt checks the name on port 443 (TLS-ALPN) or on port 80 (HTTP) and no other.
    if [ "$PAGER_WEB_PORT" = 443 ]; then
        set -- "$@" --certificatesresolvers.letsencrypt.acme.tlschallenge=true
    else
        set -- "$@" --certificatesresolvers.letsencrypt.acme.httpchallenge.entrypoint=web
    fi
fi

exec traefik "$@"
