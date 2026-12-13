#!/bin/sh
set -eu

NAME=polyglav
REPO=https://github.com/polyglav/polyglav
WWW=/var/www/polyglav
ROOT=$WWW/site
DOMAIN=${POLYGLAV_DOMAIN:-}
EMAIL=${POLYGLAV_EMAIL:-}

say() {
    printf '%s\n' "$*"
}

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

usage() {
    cat <<'EOF'
Usage: install.sh [--domain HOST] [--email ADDRESS]

Provision the static Polyglav site on a Debian or Ubuntu server with
nginx, a Let's Encrypt certificate, and a firewall.

Environment:
  POLYGLAV_DOMAIN  Hostname to serve (required)
  POLYGLAV_EMAIL   Let's Encrypt contact address (optional)

Without POLYGLAV_EMAIL, certbot registers without a contact address.
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --domain)
            [ $# -ge 2 ] || die "--domain needs a value"
            DOMAIN=$2
            shift 2
            ;;
        --email)
            [ $# -ge 2 ] || die "--email needs a value"
            EMAIL=$2
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "unknown argument: $1"
            ;;
    esac
done

[ -n "$DOMAIN" ] || die "set POLYGLAV_DOMAIN or pass --domain"
case "$DOMAIN" in
    *[!A-Za-z0-9.-]*) die "domain must be a hostname: $DOMAIN" ;;
esac

command -v apt-get >/dev/null 2>&1 || die "this script targets Debian and Ubuntu (apt-get)"

run_root() {
    if [ "$(id -u 2>/dev/null || echo 1)" = "0" ]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    else
        return 1
    fi
}

say "Provisioning $DOMAIN"
say ""

run_root apt-get update -qq
run_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nginx certbot curl git ca-certificates ufw

if [ -d "$WWW/.git" ]; then
    say "Updating $WWW"
    run_root git -C "$WWW" fetch --quiet
    run_root git -C "$WWW" reset --hard --quiet '@{u}'
elif [ -e "$WWW" ]; then
    die "$WWW exists and is not a git checkout"
else
    say "Cloning $REPO"
    run_root git clone --quiet --depth 1 "$REPO" "$WWW"
fi

[ -f "$ROOT/index.html" ] || die "$ROOT/index.html is missing"

say "Configuring nginx"
run_root tee /etc/nginx/sites-available/$NAME >/dev/null <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    root $ROOT;
    index index.html;
    server_tokens off;

    location ^~ /.well-known/acme-challenge/ {
        root $ROOT;
    }

    location / {
        try_files \$uri \$uri/ =404;
    }
}
EOF

run_root rm -f /etc/nginx/sites-enabled/default
run_root ln -sfn /etc/nginx/sites-available/$NAME /etc/nginx/sites-enabled/$NAME
run_root nginx -t
run_root systemctl reload-or-restart nginx
run_root curl -fsS -o /dev/null -H "Host: $DOMAIN" http://127.0.0.1/

CERT=/etc/letsencrypt/live/$DOMAIN/fullchain.pem
if run_root test -f "$CERT"; then
    say "Keeping the existing certificate for $DOMAIN"
elif [ -n "$EMAIL" ]; then
    say "Requesting a certificate for $DOMAIN"
    run_root certbot certonly --webroot -w "$ROOT" -d "$DOMAIN" \
        --email "$EMAIL" --agree-tos --non-interactive \
        --deploy-hook "systemctl reload nginx"
else
    say "Requesting a certificate for $DOMAIN without a contact address"
    run_root certbot certonly --webroot -w "$ROOT" -d "$DOMAIN" \
        --register-unsafely-without-email --agree-tos --non-interactive \
        --deploy-hook "systemctl reload nginx"
fi

say "Enabling https"
run_root tee /etc/nginx/sites-available/$NAME >/dev/null <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    location ^~ /.well-known/acme-challenge/ {
        root $ROOT;
    }

    location / {
        return 301 https://$DOMAIN\$request_uri;
    }
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name $DOMAIN;

    root $ROOT;
    index index.html;
    server_tokens off;

    ssl_certificate /etc/letsencrypt/live/$DOMAIN/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$DOMAIN/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;

    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;

    location /assets/ {
        try_files \$uri =404;
    }

    location / {
        try_files \$uri \$uri/ =404;
    }
}
EOF

run_root nginx -t
run_root systemctl reload-or-restart nginx

if command -v ufw >/dev/null 2>&1; then
    say "Allowing ssh, http, and https"
    run_root ufw allow 22/tcp
    run_root ufw allow 80/tcp
    run_root ufw allow 443/tcp
fi

if run_root curl -fsS -o /dev/null "https://$DOMAIN/"; then
    say "Site is live at https://$DOMAIN/"
else
    say "Site responds on this host; check DNS for $DOMAIN"
fi

run_root certbot renew --dry-run
