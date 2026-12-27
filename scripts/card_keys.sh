#!/usr/bin/env bash
# Karta akkauntining API kalitini (my.telegram.org) bir yoki bir nechta botga joylaydi.
#
#   bash scripts/card_keys.sh                               — shu papkadagi botga
#   bash scripts/card_keys.sh /root/kino_bot /root/kino_bot2 — ikkala botga
#
# api_hash ekranda ko'rinmaydi, buyruqlar tarixiga tushmaydi. Botni qayta ishga tushirish shart emas.
set -euo pipefail

[ $# -gt 0 ] || set -- "$(cd "$(dirname "$0")/.." && pwd)"
for dir in "$@"; do
  [ -f "$dir/docker-compose.yml" ] || { echo "❌ Bot papkasi emas: $dir"; exit 1; }
done

read -rp "api_id: " api_id
[[ "$api_id" =~ ^[0-9]{4,12}$ ]] || { echo "❌ api_id faqat raqamlardan iborat bo'ladi."; exit 1; }
read -rsp "api_hash (yozganingiz ko'rinmaydi): " api_hash; echo
[[ "$api_hash" =~ ^[0-9a-fA-F]{32}$ ]] || { echo "❌ api_hash 32 ta belgidan (0-9, a-f) iborat bo'ladi."; exit 1; }

umask 077
for dir in "$@"; do
  mkdir -p "$dir/state"
  tmp=$(mktemp "$dir/state/.card_api.XXXXXX")
  printf '{"id": %s, "hash": "%s"}' "$api_id" "$api_hash" > "$tmp"
  mv -f "$tmp" "$dir/state/card_api.json"
  echo "✅ Saqlandi: $dir"
done
echo "Endi botda: 💎 Premium sozlamalari → 💳 Karta to'lovi → 🔗 Akkauntni ulash"
