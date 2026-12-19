#!/usr/bin/env bash
# Teste do hook (construção 1/3): só anexa a entrada do evento a um log local.
# Não chama rede nem Python, para caber no prazo curto do SessionEnd.
# Uso no settings.json: bash ".../scripts/registrar_hook.sh" SessionEnd
dir="$(cd "$(dirname "$0")/.." && pwd)/logs"
mkdir -p "$dir"
{
  printf '%s\t%s\t' "$(date -Iseconds)" "${1:-sem-evento}"
  tr -d '\r\n'
  printf '\n'
} >> "$dir/hooks.log"
exit 0
