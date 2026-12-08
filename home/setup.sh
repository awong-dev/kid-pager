#!/bin/sh
# First-time configuration of the home stack: writes pager.env and .env next to this file. By
# default the stack runs its own Traefik with a Let's Encrypt certificate; with --own-proxy it
# stays behind your reverse proxy, and this prints what to add to nginx or traefik. It starts
# nothing and never overwrites an existing file without --force. README.md, "Install and first run".
set -eu
cd "$(dirname "$0")"

# Where docker-compose.yml publishes the app servers unless .env says otherwise.
HTTP_LOCAL=18480 MQTT_LOCAL=11883

usage() {
    cat <<'EOF'
Usage: ./setup.sh [options]
       ./setup.sh --print-proxy [--proxy nginx|traefik|both]

  --host NAME          the name pagers, phones and browsers use for this machine,
                       e.g. a dynamic-DNS name (asked for when missing)
  --path PATH          where the app is served (default /kid-pager; / for the root)
  --web-port N         the https port of the web app, as the internet sees it
                       (default 443)
  --mqtt-port N        the port pagers connect to (MQTT over TLS), as the internet
                       sees it (default 8883)
  --email ADDR         an address for Let's Encrypt to register the certificate
                       under (optional)
  --own-proxy          do not run the stack's own Traefik: a reverse proxy you
                       already run answers on those ports and terminates TLS
  --proxy KIND         with --own-proxy (which it implies): print configuration
                       for nginx, traefik or both (default both)
  --upstream ADDR      with --own-proxy (which it implies): the address your proxy
                       reaches this machine at (default 127.0.0.1). An IP address
                       other than 127.0.0.1, such as the Docker bridge 172.17.0.1
                       for a proxy in a container, also becomes the address the
                       app ports listen on.
  --print-proxy        write nothing; print the proxy configuration for the
                       pager.env and .env that are already here
  --force              replace an existing pager.env and .env (the old ones are kept
                       as *.bak)
  -h, --help           this text
EOF
}

die() {
    echo "setup.sh: $*" >&2
    exit 1
}

host="" path="" web_port="" mqtt_port="" proxy="" upstream="" email=""
force=0 print_only=0 own_proxy=0
while [ $# -gt 0 ]; do
    case "$1" in
    --host) host="${2:?--host needs a value}"; shift 2 ;;
    --path) path="${2:?--path needs a value}"; shift 2 ;;
    --web-port) web_port="${2:?--web-port needs a value}"; shift 2 ;;
    --mqtt-port) mqtt_port="${2:?--mqtt-port needs a value}"; shift 2 ;;
    --email) email="${2:?--email needs a value}"; shift 2 ;;
    --own-proxy) own_proxy=1; shift ;;
    --proxy) proxy="${2:?--proxy needs a value}"; own_proxy=1; shift 2 ;;
    --upstream) upstream="${2:?--upstream needs a value}"; own_proxy=1; shift 2 ;;
    --print-proxy) print_only=1; shift ;;
    --force) force=1; shift ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; die "unknown option: $1" ;;
    esac
done

case "${proxy:-both}" in
nginx | traefik | both) ;;
*) die "--proxy is nginx, traefik or both, not $proxy" ;;
esac

# value FILE KEY: the last KEY=... in FILE, or nothing.
value() {
    [ -f "$1" ] || return 0
    sed -n "s/^$2=//p" "$1" | tail -n 1
}

# An address is an IPv4 literal when it has only digits and dots.
is_ip() {
    case "$1" in
    *[!0-9.]* | '') return 1 ;;
    *) return 0 ;;
    esac
}

print_nginx() {
    cat <<EOF
---- nginx ----------------------------------------------------------------
Inside the server { } block that answers https://$host$url_port (within http { }):

    location $app_path/ {
        proxy_pass http://$upstream:$http_local;    # no path after the port
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host \$http_host;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_buffering off;                       # the live-update stream
        proxy_read_timeout 1h;
        client_max_body_size 16m;
    }
EOF
    if [ -n "$app_path" ]; then
        echo "    location = $app_path { return 308 $app_path/; }"
    else
        echo "    location /internal/ { return 404; }"
    fi
    cat <<EOF

For pagers, at the top level of nginx.conf (not inside http { }; needs the
stream module), with the certificate of https://$host$url_port:

    stream {
        server {
            listen $mqtt_port ssl;
            ssl_certificate     /path/to/fullchain.pem;
            ssl_certificate_key /path/to/privkey.pem;
            ssl_protocols TLSv1.2 TLSv1.3;         # the pager's modem speaks TLS 1.2
            proxy_timeout 1h;                      # a sleeping pager stays connected
            proxy_pass $upstream:$mqtt_local;
        }
    }
EOF
}

print_traefik() {
    rule="Host(\`$host\`)"
    if [ -n "$app_path" ]; then
        rule="$rule && PathPrefix(\`$app_path\`)"
    else
        rule="$rule && !PathPrefix(\`/internal/\`)"
    fi
    cat <<EOF
---- traefik --------------------------------------------------------------
Dynamic configuration (a file your file provider loads). "websecure" is the
entry point that answers https://$host$url_port and "letsencrypt" your
certificate resolver: use your own names.

    http:
      routers:
        kid-pager:
          rule: "$rule"
          entryPoints: [websecure]
          service: kid-pager
          tls:
            certResolver: letsencrypt
      services:
        kid-pager:
          loadBalancer:
            servers:
              - url: "http://$upstream:$http_local"
    tcp:
      routers:
        kid-pager-mqtt:
          rule: "HostSNI(\`*\`)"
          entryPoints: [pager-mqtt]
          service: kid-pager-mqtt
          tls:
            certResolver: letsencrypt
            domains:
              - main: "$host"
      services:
        kid-pager-mqtt:
          loadBalancer:
            servers:
              - address: "$upstream:$mqtt_local"

and a new entry point for pagers in the static configuration:

    entryPoints:
      pager-mqtt:
        address: ":$mqtt_port"
EOF
}

print_proxy() {
    app_path="${path:-/kid-pager}"
    app_path="${app_path%/}"
    url_port=":$web_port"
    [ "$web_port" != 443 ] || url_port=""
    echo
    echo "Add this to your reverse proxy, then reload it:"
    echo
    case "${proxy:-both}" in
    nginx) print_nginx ;;
    traefik) print_traefik ;;
    both) print_nginx; echo; print_traefik ;;
    esac
    cat <<EOF

Router: forward TCP port $mqtt_port to your proxy, like port $web_port.
EOF
    print_next
}

print_traefik_stack() {
    app_path="${path:-/kid-pager}"
    app_path="${app_path%/}"
    url_port=":$web_port"
    acme_port="" acme_check="port 443"
    if [ "$web_port" = 443 ]; then
        url_port=""
    else
        acme_port=", and port 80 to port 80"
        acme_check="port 80"
    fi
    cat <<EOF

The stack runs its own Traefik, which gets a certificate for $host
from Let's Encrypt.

Router: forward TCP ports $web_port and $mqtt_port to the same ports of this
machine$acme_port. $host must already lead to your
router: Let's Encrypt checks it on $acme_check.
EOF
    print_next
}

# The part both ways of running share. Uses host, mqtt_port, url_port and app_path.
print_next() {
    cat <<EOF
Pagers on Soracom Beam use the pager port too: the Beam group's destination is
mqtts://$host:$mqtt_port.

Then:
  docker compose up -d
and open https://$host$url_port$app_path/ to create the first admin.

Check from a phone on mobile data, not your Wi-Fi, that pagers can reach you:
  openssl s_client -connect $host:$mqtt_port
It must show a certificate for $host from a public authority. The relay reads
it from that same address to tell pagers which authority to trust, and gives
out no setup code until it can.

Before you add pagers, put the Soracom key and the cell-tower lookup key in
pager.env: README.md, "Soracom SIMs" and "Cell-tower location".
EOF
}

# The port of a compose bind value such as 127.0.0.1:18480, or the default.
bind_port() { # bind_port KEY DEFAULT
    v=$(value .env "$1")
    [ -n "$v" ] || { echo "$2"; return; }
    echo "${v##*:}"
}

if [ "$print_only" = 1 ]; then
    [ -f pager.env ] || die "there is no pager.env here yet; run ./setup.sh first"
    [ "$(value pager.env TLS_MODE)" = proxy ] ||
        die "pager.env is not set up for your own reverse proxy (TLS_MODE=proxy); there is nothing to print"
    host=$(value pager.env PAGER_HOST)
    path=$(value pager.env PAGER_PATH)
    web_port=$(value .env PAGER_WEB_PORT)
    mqtt_port=$(value .env PAGER_MQTT_PORT)
    http_local=$(bind_port PAGER_APP_HTTP_BIND "$HTTP_LOCAL")
    mqtt_local=$(bind_port PAGER_APP_MQTT_BIND "$MQTT_LOCAL")
    if [ -z "$upstream" ]; then
        bind=$(value .env PAGER_APP_HTTP_BIND)
        case "$bind" in
        *:*) upstream="${bind%:*}" ;;
        esac
    fi
    upstream="${upstream:-127.0.0.1}"
    web_port="${web_port:-443}" mqtt_port="${mqtt_port:-8883}"
    print_proxy
    exit 0
fi

if [ "$force" = 0 ]; then
    for f in pager.env .env; do
        [ ! -e "$f" ] || die "$f already exists; edit it, pass --force to start over, or --print-proxy to see the proxy configuration again"
    done
fi

interactive=0
[ -t 0 ] && interactive=1

ask() { # ask VAR "question" [default]
    [ "$interactive" = 1 ] || return 0
    if [ -n "${3:-}" ]; then
        printf '%s [%s]: ' "$2" "$3"
    else
        printf '%s: ' "$2"
    fi
    read -r reply || reply=""
    [ -n "$reply" ] || reply="${3:-}"
    eval "$1=\$reply"
}

if [ -z "$host" ]; then
    ask host "Name of this server as the internet sees it (e.g. myhome.dedyn.io)"
fi
[ -n "$host" ] || die "a host name is required: --host NAME"
case "$host" in
*[!A-Za-z0-9.:-]* | *://*) die "the host is a bare name or IP address, not $host" ;;
esac

if [ "$own_proxy" = 0 ]; then
    answer=""
    ask answer "Do you already run a reverse proxy (nginx, traefik) to put this behind? (yes/no)" no
    case "$answer" in
    [Yy]*) own_proxy=1 ;;
    esac
fi
[ -n "$web_port" ] || ask web_port "The https port of the web app, as the internet sees it" 443
[ -n "$mqtt_port" ] || ask mqtt_port "The port pagers connect to, as the internet sees it" 8883
if [ "$own_proxy" = 1 ]; then
    [ -n "$proxy" ] || ask proxy "Print configuration for nginx, traefik or both" both
else
    [ -n "$email" ] || ask email "An email address for Let's Encrypt (optional)"
fi
case "$email" in
*[!A-Za-z0-9@._+-]*) die "--email is an email address, not $email" ;;
esac
case "${proxy:-both}" in
nginx | traefik | both) ;;
*) die "--proxy is nginx, traefik or both, not $proxy" ;;
esac

case "${path:-/kid-pager}" in
/ | /*) ;;
*) die "--path starts with /, like /kid-pager" ;;
esac

check_port() { # check_port NAME VALUE
    case "$2" in
    '' | *[!0-9]*) die "$1 is a port number, not $2" ;;
    esac
    [ "$2" -ge 1 ] && [ "$2" -le 65535 ] || die "$1 is a port number from 1 to 65535, not $2"
}

web_port="${web_port:-443}" mqtt_port="${mqtt_port:-8883}"
check_port --web-port "$web_port"
check_port --mqtt-port "$mqtt_port"
[ "$web_port" != "$mqtt_port" ] || die "the web and pager ports must differ"
upstream="${upstream:-127.0.0.1}"
case "$upstream" in
*[!A-Za-z0-9.-]*) die "--upstream is a name or an IPv4 address, not $upstream" ;;
esac

if [ "$force" = 1 ]; then
    for f in pager.env .env; do
        [ ! -e "$f" ] || mv "$f" "$f.bak"
    done
fi

{
    echo "# Written by setup.sh. Nothing here is secret: the stack generates every password and key"
    echo "# into data/. pager.env.example explains each value."
    echo "PAGER_HOST=$host"
    if [ "$own_proxy" = 1 ]; then
        echo "# proxy: your reverse proxy terminates TLS for the web app and for pagers."
        echo "TLS_MODE=proxy"
    else
        echo "# letsencrypt: the stack's own Traefik terminates TLS for the web app and for pagers,"
        echo "# with a certificate it gets from Let's Encrypt."
        echo "TLS_MODE=letsencrypt"
        echo "LETSENCRYPT_EMAIL=$email"
    fi
    [ -z "$path" ] || echo "PAGER_PATH=$path"
} >pager.env

{
    echo "# Written by setup.sh; read by docker compose. docker-compose.yml explains each value."
    echo "# The web app's and the pagers' ports, as the outside world dials them. Pagers store the"
    echo "# pager port: choose before you provision any."
    echo "PAGER_WEB_PORT=$web_port"
    echo "PAGER_MQTT_PORT=$mqtt_port"
    if [ "$own_proxy" = 0 ]; then
        echo "# The stack's own Traefik, for every docker compose command here."
        echo "COMPOSE_FILE=docker-compose.yml:docker-compose.with-tls-termination.yml"
        if [ "$web_port" != 443 ]; then
            echo "# Let's Encrypt checks the name on port 80 when the web app is not on 443."
            echo "PAGER_HTTP_BIND=80"
        fi
    elif is_ip "$upstream" && [ "$upstream" != 127.0.0.1 ]; then
        echo "# Where the proxy reaches the relay and the broker."
        echo "PAGER_APP_HTTP_BIND=$upstream:$HTTP_LOCAL"
        echo "PAGER_APP_MQTT_BIND=$upstream:$MQTT_LOCAL"
    fi
} >.env

echo
echo "Wrote $(pwd)/pager.env and $(pwd)/.env"
if [ "$own_proxy" = 0 ]; then
    print_traefik_stack
    exit 0
fi
http_local=$HTTP_LOCAL mqtt_local=$MQTT_LOCAL
print_proxy
if ! is_ip "$upstream"; then
    cat <<EOF

$upstream is a name, so the app ports still listen on 127.0.0.1 only. If your
proxy cannot reach that, set PAGER_APP_HTTP_BIND and PAGER_APP_MQTT_BIND in .env
(docker-compose.yml).
EOF
fi
