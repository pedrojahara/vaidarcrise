#!/bin/zsh
# Atualização agendada: lê as manchetes do dia anterior, calcula, escreve o post, gera o site
# e publica (git push -> GitHub Pages). Só publica uma vez por dia.
# Uso manual: ./run.sh            (atualização do dia; se já houver uma hoje, só coleta)
#             ./run.sh --forcar   (publica de novo hoje)
#             ./run.sh --sem-llm  (só dados, sem ler notícias)
#             ./run.sh --coletar  (junta manchetes ao acervo local; se a rodada do dia ficou pela metade, publica e manda
#                                  o que está pronto ou refaz o que faltou, ver o_que_falta())
set -u
cd "$(dirname "$0")"
export PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
export LANG=pt_BR.UTF-8
mkdir -p logs

# Passos que falharam sem derrubar a rodada. A rodada SEGUE (o post do dia vale
# mais que a completude), mas o exit code deixa de fingir sucesso: com exit 0 o
# unico canal que sobrava era a notificacao do macOS, efemera, e em 30/11/2026 a
# limpeza da lista do Resend estourou ConnectionError e ninguem soube — os
# "unsubscribed" nao foram removidos, e o proprio script diz que a LGPD exige.
# Com exit!=0 o scan de launchctl do health_check ve, e tres dias seguidos viram
# pedido ao Pedro (regra de 23/11).
#
# O `git pull` NAO entra aqui de proposito: "seguindo com a copia local" e um
# fallback desenhado, e marca-lo faria a rodada sair !=0 em toda manha sem rede.
falhas=()
aviso() {
  echo "aviso: $1"
  falhas+=("$1")
}

# O dia terminou quando o registro tem a linha "fim" de hoje e, com o e-mail diário ligado, o e-mail de hoje saiu.
dia_completo() {
  local hoje=$(date +%Y-%m-%d)
  grep -q "^=== ${hoje}T[^ ]* fim" "logs/run-$(date +%Y-%m).log" 2>/dev/null || return 1
  [[ "$(jq -r '.envio_diario' config/newsletter.json)" != "true" ]] && return 0
  jq -e --arg d "$hoje" 'has($d)' logs/envios.json > /dev/null 2>&1
}
# Uma rodada inteira está em andamento: a trava dela existe e tem menos de 7 horas (a escrita pode seguir corrigindo
# até as 10h). A mais velha é de uma rodada que o Mac interrompeu (desligou, travou) e não vale mais.
rodando() {
  [[ -n "$(find logs/.rodada -maxdepth 0 -mmin -420 2>/dev/null)" ]]
}

rede() { curl -fsS -o /dev/null --max-time 20 https://github.com 2>/dev/null; }
publica() {
  local i
  for i in 1 2 3 4; do
    git push -q origin main && return 0
    echo "push falhou (tentativa $i)"; sleep $((2 ** i))
  done
  return 1
}
# Há commit da rodada que não subiu (o Mac estava sem rede)? Com um commit feito à mão no meio, não: a coleta não
# publica trabalho de ninguém, e a rodada das 4h leva tudo, como sempre.
pendente() {
  local s="$(git log --format=%s origin/main..main 2>/dev/null)"
  [[ -n "$s" ]] && ! grep -qvE '^(Post de|Texto do dia conferido de) ' <<< "$s"
}
# O texto de hoje está pronto (a última rodada do dia tem o post)?
texto_pronto() {
  local r="$(ls runs/$(date +%Y-%m-%d)T*.json 2>/dev/null | tail -1)"
  [[ -n "$r" ]] && jq -e '.post.ok == true' "$r" > /dev/null 2>&1
}
# As vezes que a rodada de hoje rodou de novo, sem contar as que o Mac terminou sem rede.
feitas() {
  local d=$(date +%Y-%m-%d) log="logs/run-$(date +%Y-%m).log" n s
  n=$(grep -c "^=== ${d}T[^ ]* início (de novo" "$log" 2>/dev/null)
  s=$(grep -c "^=== ${d}T[^ ]* sem rede no fim; esta vez não conta" "$log" 2>/dev/null)
  echo $(( ${n:-0} - ${s:-0} ))
}
# Um dia que espera o Pedro: com a data numa linha de logs/segurar, a coleta não publica, não refaz e não manda nada.
segurado() { grep -qx "$(date +%Y-%m-%d)" logs/segurar 2>/dev/null; }
# O que falta hoje: "entregar" (o texto está pronto, ou há post que não subiu: só o push e o e-mail, sem limite de
# vezes), "refazer" (não há texto: a rodada inteira, até duas vezes, entre 5h e 18h) ou nada.
o_que_falta() {
  local h=$((10#$(date +%H)))
  segurado || rodando && return
  if ! dia_completo && ! texto_pronto && (( h >= 5 && h < 18 && $(feitas) < 2 )); then echo refazer
  elif pendente; then echo entregar
  elif ! dia_completo && texto_pronto && (( h >= 5 && h < 20 )); then echo entregar
  fi
}
# O e-mail não sai duas vezes: src/newsletter.py confere logs/envios.json e o nome do envio no Resend.
entrega() {
  mkdir logs/.rodada 2>/dev/null || return 0
  trap 'rmdir logs/.rodada 2>/dev/null' EXIT
  git pull --rebase --quiet origin main || { echo "entrega: git pull falhou; tenta na próxima hora"; return 1; }
  if pendente; then
    publica || { echo "entrega: o push falhou; tenta na próxima hora"; return 1; }
    echo "entrega: o que faltava está no site"
  fi
  if texto_pronto && [[ "$(jq -r '.envio_diario' config/newsletter.json)" == "true" ]]; then
    local chave
    chave=$(security find-generic-password -a vaidarcrise -s vaidarcrise-resend -w 2>/dev/null) || { echo "entrega: a chave do Resend não está no Chaves"; return 1; }
    RESEND_API_KEY="$chave" .venv/bin/python src/newsletter.py --hoje
  fi
}

if [[ "${1:-}" == "--coletar" ]]; then
  exec >> "logs/coleta-$(date +%Y-%m).log" 2>&1
  echo "$(date '+%Y-%m-%dT%H:%M:%S%z') $(.venv/bin/python src/run.py --coletar | tail -1)"
  # O dia que ficou pela metade (o Mac sem rede na rodada das 4h) se resolve aqui. Sem rede, espera por ela até perto
  # da próxima coleta e olha a cada minuto: o que falta sai logo que o Mac reconecta.
  falta=$(o_que_falta)
  [[ -z "$falta" ]] && exit 0
  if ! rede; then
    echo "$(date '+%Y-%m-%dT%H:%M:%S%z') falta $falta e o Mac está sem rede; espera por ela"
    fim=$(( $(date +%s) + ${VDC_ESPERA_S:-3120} ))
    until rede; do
      (( $(date +%s) >= fim )) && exit 0
      sleep ${VDC_PASSO_S:-60}
    done
    falta=$(o_que_falta)  # a espera pode ter passado da hora, ou outra rodada pode ter resolvido
  fi
  case "$falta" in
    entregar) echo "$(date '+%Y-%m-%dT%H:%M:%S%z') falta entregar o de hoje"; entrega ;;
    refazer)
      echo "$(date '+%Y-%m-%dT%H:%M:%S%z') a rodada de hoje não terminou; roda de novo (vez $(( $(feitas) + 1 )))"
      VDC_DE_NOVO=$(( $(feitas) + 1 )) exec /bin/zsh ./run.sh ;;
  esac
  exit 0
fi

exec >> "logs/run-$(date +%Y-%m).log" 2>&1
# Uma rodada inteira por vez: a que roda de novo (acima) não começa no meio de outra.
if ! mkdir logs/.rodada 2>/dev/null; then
  if rodando; then
    echo "=== $(date '+%Y-%m-%dT%H:%M:%S%z') outra rodada em andamento; esta não roda"
    exit 0
  fi
  touch logs/.rodada
fi
trap '[[ -n "${VDC_DE_NOVO:-}" ]] && ! rede && echo "=== $(date "+%Y-%m-%dT%H:%M:%S%z") sem rede no fim; esta vez não conta"; rmdir logs/.rodada 2>/dev/null' EXIT
echo "=== $(date '+%Y-%m-%dT%H:%M:%S%z') início${VDC_DE_NOVO:+ (de novo, vez $VDC_DE_NOVO, porque a rodada de hoje não terminou)}"

git pull --rebase --quiet origin main || echo "aviso: git pull falhou; seguindo com a cópia local"

if ! /usr/bin/caffeinate -i .venv/bin/python src/run.py "$@"; then
  echo "ERRO: a rodada falhou; nada foi publicado"
  if [[ "${VDC_DE_NOVO:-}" == "2" ]]; then
    /usr/bin/osascript -e 'display notification "A rodada de hoje falhou de novo; o post e o e-mail não saíram (veja logs/run)" with title "Vai dar crise?"' || true
  fi
  exit 1
fi

direcao=$(jq -r '.direcao' docs/data.json)
git add -A runs data docs
if git diff --cached --quiet; then
  echo "nada mudou"
else
  git commit -q -m "Post de $(date '+%d/%m/%Y'): risco ${direcao}"
fi
# Sobe também o commit de uma rodada anterior que ficou sem rede, mesmo quando nada mudou agora.
if [[ -z "$(git log --format=%h origin/main..main)" ]] || publica; then
  echo "=== $(date '+%Y-%m-%dT%H:%M:%S%z') post publicado (direção ${direcao})"
else
  echo "=== $(date '+%Y-%m-%dT%H:%M:%S%z') post pronto, mas não subiu; a coleta publica quando a rede voltar"
fi

# O site não cria página de pergunta sozinho: quando a rodada sente falta de uma (src/base_site.py, falta_pagina()),
# o aviso fica no registro do dia e aparece como notificação no Mac, para o Pedro decidir.
ultimo=$(ls runs/*.json 2>/dev/null | tail -1)
if [[ -n "$ultimo" ]]; then
  jq -r '.avisos_ao_pedro[]?' "$ultimo" | while IFS= read -r aviso; do
    echo "aviso ao Pedro: $aviso"
    /usr/bin/osascript -e "display notification \"${aviso//\"/}\" with title \"Vai dar crise?\" subtitle \"Falta uma página?\"" || true
  done
fi

# O texto do dia (src/fundo.py, guia em FUNDO.md) normalmente já saiu em src/run.py. Aqui, num segundo push, o Mac
# reconfere as fontes dos textos feitos na nuvem e, se o texto de hoje faltar, tenta de novo (o guarda de --hoje).
# Antes, a memória do momento junta os fatos do dia; no domingo, revê as histórias.
if [[ "${1:-}" != "--sem-llm" ]]; then
  .venv/bin/python src/memoria.py dia || aviso "a memória do dia falhou"
  if [[ "$(date +%u)" == "7" ]]; then
    .venv/bin/python src/memoria.py historias --semana || aviso "a revisão das histórias falhou"
  fi
  # Texto feito na nuvem (que não abre as fontes): o Mac abre as fontes e tira a frase que não confere.
  .venv/bin/python src/fundo.py --reconfere --grava || aviso "a reconferência das fontes falhou"
  /usr/bin/caffeinate -i .venv/bin/python src/fundo.py --hoje --grava --limite-min 65 || aviso "o texto do dia falhou"
  .venv/bin/python src/build_site.py > /dev/null || aviso "o site não foi gerado de novo"
  git add -A runs base/memoria docs
  if ! git diff --cached --quiet; then
    git commit -q -m "Texto do dia conferido de $(date '+%d/%m/%Y')"
    publica || aviso "o texto do dia não subiu"
  fi
fi
# O fato do dia por e-mail (src/newsletter.py): sai uma vez por dia, para a lista do Resend, depois que a página do dia
# está no ar. Só roda com "envio_diario" ligado em config/newsletter.json. A chave do Resend fica
# no Chaves do Mac (serviço vaidarcrise-resend) e só vive no ambiente destes comandos. Quem saiu da lista é apagado
# (a LGPD pede), e o --saude confere o domínio, a lista e o serviço de inscrição para o e-mail de amanhã.
avisa_email() {
  falhas+=("$1")
  echo "aviso ao Pedro: $1"
  /usr/bin/osascript -e "display notification \"${1//\"/}\" with title \"Vai dar crise?\" subtitle \"E-mail do fato do dia\"" || true
}
if [[ "$(jq -r '.envio_diario' config/newsletter.json)" == "true" ]]; then
  if chave_resend=$(security find-generic-password -a vaidarcrise -s vaidarcrise-resend -w 2>/dev/null); then
    RESEND_API_KEY="$chave_resend" .venv/bin/python src/newsletter.py --hoje || avisa_email "o e-mail de hoje não saiu (veja logs/run)"
    RESEND_API_KEY="$chave_resend" .venv/bin/python src/newsletter.py --limpa || aviso "a limpeza da lista falhou"
    saude=$(RESEND_API_KEY="$chave_resend" .venv/bin/python src/newsletter.py --saude 2>&1) || avisa_email "${saude//$'\n'/; }"
    unset chave_resend
  else
    avisa_email "a chave do Resend não está no Chaves; o e-mail de hoje não saiu"
  fi
fi
echo "=== $(date '+%Y-%m-%dT%H:%M:%S%z') fim (direção ${direcao})"
# A linha "fim" sai ANTES do exit: e ela que dia_completo() grepa, e a rodada de
# fato terminou. Suprimi-la faria o --coletar rodar tudo de novo, ate 2x no dia.
if (( ${#falhas[@]} )); then
  echo "=== $(date '+%Y-%m-%dT%H:%M:%S%z') ${#falhas[@]} passo(s) falharam: ${falhas[*]}"
  exit 1
fi
