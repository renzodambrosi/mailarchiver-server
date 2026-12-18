#!/bin/sh
set -eu
umask 077
set -C
admin=$(openssl rand -hex 16)
sed -e "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 24)/" \
    -e "s/^SERVER_SECRET=.*/SERVER_SECRET=$(openssl rand -hex 32)/" \
    -e "s/^ADMIN_PASSWORD=.*/ADMIN_PASSWORD=$admin/" .env.example >.env
printf 'Password iniziale admin: %s\n' "$admin"
