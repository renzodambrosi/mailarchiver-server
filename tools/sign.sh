#!/bin/bash
set -euo pipefail
export GNUPGHOME=${GNUPGHOME:-"$HOME/.local/share/mailarchiver-signing"}
key=$(gpg --batch --show-keys --with-colons tools/release-key.asc | awk -F: '$1=="fpr"{print $10;exit}')
for path in "$@"; do
  gpg --batch --yes --local-user "$key" --armor --detach-sign "$path"
  gpg --verify "$path.asc" "$path"
done
