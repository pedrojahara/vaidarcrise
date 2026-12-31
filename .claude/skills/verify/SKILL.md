---
name: verify
description: Confere no site gerado se uma mudança do Vai dar crise? ficou como devia. Use antes do commit de código, template ou configuração, e quando pedirem para testar ou conferir o site.
---

# Conferir o site

Nada aqui publica, manda e-mail ou gasta modelo. Para conferir, nunca rode `run.sh`, `src/run.py`, `src/newsletter.py --hoje` ou `--correcao`.

1. **Testes:** `.venv/bin/python -m unittest discover tests`.
2. **Site:** `.venv/bin/python src/build_site.py` refaz `docs/`. Depois, `git diff --stat -- docs ':!*.png'` só pode mostrar as páginas que a mudança queria mudar. Fora do Mac, os PNG também mudam, por causa da fonte: desfaça com `git checkout -- docs/og docs/og.png docs/email`.
3. **Olhar:** `python3 -m http.server -d docs 8000` e, no navegador da sessão, a 390 px de largura, a primeira página e uma página mudada de cada tipo. Leia o texto como a leitora do PERSONA.md e veja corte de linha, imagem e link.
4. **E-mail**, se ele mudou: `.venv/bin/python src/newsletter.py --previa` grava em `logs/email-DIA.html`. Abra e olhe.
5. **Texto do dia**, se a pesquisa ou a escrita mudou: `.venv/bin/python src/fundo.py --confere` não pode listar dia novo. Em 31/12/2026 ele listava 01, 23 e 25/12.

**Mudou código, e não só texto?** Antes do merge, rode também `/code-review high` e conserte o que for defeito de verdade.

Achou problema? Conserte e volte ao passo 1. No PR, diga o que você viu, e não só que os testes passaram. Sem navegador na sessão, diga que faltou olhar as páginas.
