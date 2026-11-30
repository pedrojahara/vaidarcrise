"""Gera o site estático em docs/ a partir dos registros em runs/.

A direção do risco vai escrita no HTML (não carregada por JavaScript) para aparecer em
prévias de links e buscadores. Cada dia tem a sua página, como foi calculada naquele dia.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import sys
from pathlib import Path

from urllib.parse import quote

import markdown
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calendario  # noqa: E402
import ritmo  # noqa: E402
import model  # noqa: E402
import og_image  # noqa: E402
import base_site  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
SITE = "https://vaidarcrise.com.br"
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
         "outubro", "novembro", "dezembro"]
DIAS_SEMANA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
JORNAIS = "Folha, Valor, Estadão, g1, InfoMoney, Poder360, Agência Brasil e Gazeta do Povo"
# Os tipos de post (PERSONA.md): o retrato, escrito à mão, fica fixo no topo; os outros saem da atualização das 04h00.
# Os resumos da semana e do mês saíram até 8/11/2026; o domingo agora é a pergunta da semana (src/fundo.py).
TIPOS_POST = {"dia": "Fato do dia", "pergunta": "Pergunta da semana", "semana": "Resumo da semana", "mes": "Resumo do mês",
              "retrato": "Retrato do Brasil"}
# O blog é uma rolagem só, do post mais novo ao mais antigo: a página principal traz os primeiros, e o resto
# chega aos poucos, de docs/posts/, enquanto a leitora rola.
POSTS_NA_PAGINA = 5
# Até 31/10/2026, cada dia tinha /resumo/ e /nota/; esses endereços levam ao post do dia e a Como funciona.
ULTIMO_DIA_COM_RESUMO_E_NOTA = "2026-10-31"
# ------------------------------------------------------------------ formatos
def num(x: float, d: int = 1) -> str:
    s = f"{abs(x):,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("−" if x < 0 and round(abs(x), d) != 0 else "") + s


def sinal(x: float, d: int = 1) -> str:
    if round(x, d) == 0:
        return num(0, d)
    return ("+" if x > 0 else "−") + num(abs(x), d)


def data_curta(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{d.day:02d}/{d.month:02d}/{d.year}"


def dia_mes(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{d.day}/{d.month}"


def data_extenso(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{DIAS_SEMANA[d.weekday()]}, {d.day} de {MESES[d.month - 1]} de {d.year}"


def hora(iso: str) -> str:
    d = dt.datetime.fromisoformat(iso)
    return f"{d.hour:02d}h{d.minute:02d}"


def verbo_pct(x: float) -> str:
    """'cresce 1,4%', 'cai 1,8%': a queda vai no verbo, não no sinal."""
    if round(x, 1) == 0:
        return "fica parado"
    return f"{'cresce' if x > 0 else 'cai'} {num(abs(x))}%"


def mes_nome(ref: str) -> str:
    return MESES[int(ref[5:7]) - 1]


# -------------------------------------------------------------------- direção
ESTADO = {"subindo": ("↑", "mais", "Subindo"), "igual": ("→", "igual", "Igual"), "caindo": ("↓", "menos", "Caindo"),
          "encolhendo": ("↓", "mais", "Encolhendo")}
LADO_PRESSAO = {1: ("Piorou", "mais"), 0: ("Igual", "igual"), -1: ("Melhorou", "menos"), None: ("Sem dado", "igual")}
# O verbo de cada lado, no singular e no plural, para a frase que cita as pressões pelo nome.
VERBO_PRESSAO = {1: ("piorou", "pioraram"), 0: ("ficou igual", "ficaram iguais"), -1: ("melhorou", "melhoraram"),
                 None: ("ficou sem dado", "ficaram sem dado")}
LADO_RITMO = {1: ("Desacelerou", "mais"), 0: ("Igual", "igual"), -1: ("Acelerou", "menos"), None: ("Sem dado", "igual")}
LADO_EMPREGO = {1: ("Piorou", "mais"), 0: ("Igual", "igual"), -1: ("Melhorou", "menos"), None: ("Sem dado", "igual")}


def mes_ano(ref: str, com_ano: bool | None = None, hoje: str | None = None) -> str:
    """'junho' ou 'junho de 2025' (o ano só quando não é o de hoje)."""
    nome = MESES[int(ref[5:7]) - 1]
    if com_ano or (com_ano is None and hoje and ref[:4] != hoje[:4]):
        return f"{nome} de {ref[:4]}"
    return nome


def _quando(m: dict) -> str:
    """'de junho a setembro' (dado mensal) ou 'do fim de julho a 30/10' (dado diário)."""
    a, b = m["ref_antes"], m["ref"]
    if m.get("dia") and len(m["dia"]) == 10 and m["dia"][:7] == b and m.get("diario"):
        return f"do fim de {mes_nome(a)} a {dia_mes(m['dia'])}"
    return f"de {mes_nome(a)} a {mes_nome(b)}"


def _casas(m: dict) -> int:
    """Uma casa, ou duas quando, com uma, a mudança mostrada contradiria o vaivém (82,0% para 82,9% parece 0,9 ponto,
    menos que o corte de 0,95, mas a mudança de verdade foi 0,98)."""
    if m.get("corte") is None or m.get("agora") is None or m.get("antes") is None:
        return 1
    vista = abs(round(m["agora"], 1) - round(m["antes"], 1))
    passou = m.get("lado") not in (None, 0)
    return 2 if (passou and vista <= m["corte"]) or (not passou and vista > m["corte"]) else 1


def _de_para(m: dict, casas: int, unidade: str) -> str:
    """'foi de 7,6% para 7,9%', ou 'ficou em 7,9%' quando os dois números, arredondados, dão o mesmo."""
    a, b = num(m["antes"], casas), num(m["agora"], casas)
    return f"ficou em {b}{unidade}" if a == b else f"foi de {a}{unidade} para {b}{unidade}"


def _quanto_normal(m: dict, unidade: str, casas: int = 1, de: str = "") -> str:
    """A mudança de 3 meses contra o vaivém normal dela, numa frase que se explica sozinha:
    'A alta de 0,98 ponto passou raspando do vaivém normal de 3 meses, que vai até 0,95 ponto.'"""
    mud, corte = abs(m["mudanca"]), m["corte"]
    # Em pontos, a frase usa a diferença dos dois números que a linha mostra, para a conta bater com o que se lê.
    vista = (abs(round(m["agora"], casas) - round(m["antes"], casas))
             if unidade == " ponto" and m.get("agora") is not None and m.get("antes") is not None else mud)

    def med(v: float, d: int) -> str:
        return f"{num(v, d)}{unidade}" + ("s" if unidade == " ponto" and round(v, d) >= 2 else "")
    c = med(corte, 2 if corte < 1 else 1)
    if round(vista, casas) == 0:
        inicio = f"A mudança{de}"
    else:
        inicio = f"A {'alta' if m['mudanca'] > 0 else 'queda'} de {med(vista, casas)}{de}"
    do_dia = m.get("lado_do_dia")
    if do_dia is not None and do_dia != m["lado"] and m.get("dias_seguidos"):
        # Dólar e juro de 10 anos (src/direcao.py, persiste_dias): o número de hoje já está do outro lado do vaivém,
        # mas a pressão só troca de lado quando isso dura os dias pedidos.
        k = m["dias_seguidos"]
        ha = "só no último dia útil" if k == 1 else f"só nos últimos {k} dias úteis"
        if do_dia == 0:
            return f"{inicio} voltou para dentro do vaivém normal de 3 meses, que vai até {c}, {ha}."
        return f"{inicio} passou do vaivém normal de 3 meses, que vai até {c}, {ha}."
    if m["lado"] in (None, 0):
        verbo = "ficou dentro do"
    elif mud < 1.25 * corte:
        verbo = "passou raspando do"
    else:
        verbo = "passou do"
    return f"{inicio} {verbo} vaivém normal de 3 meses, que vai até {c}."


def folga_ctx(pid: str, f: dict | None, teto: float | None = None) -> dict | None:
    """A folga de uma parte: o nível de hoje contra todos os meses desde o começo da série. A página mostra só a
    frase; o rótulo (Nenhuma a Muita) fica no data.json."""
    if not f:
        return None
    p, desde = f["pior_que_pct"], f["desde"]
    frases = {
        "contas": ("A dívida", "mais alta", "mais baixa", "está no maior valor desde"),
        "parcelas": ("A parte da renda que vai para dívidas", "mais alta", "mais baixa", "é a maior desde"),
        "mercado": ("O juro de 10 anos", "mais alto", "mais baixo", "é o maior desde"),
        "inflacao": ("A inflação esperada", "mais alta", "mais baixa", "é a maior desde"),
        "juro": ("Descontada a inflação esperada, a Selic", "mais alta", "mais baixa", "é a maior desde"),
        "emprego": ("O desemprego", "mais alto", "mais baixo", "é o maior desde"),
        # Na renda, o lado ruim é cair: "pior que" quer dizer mais baixa.
        "renda": ("A renda média do trabalho", "mais baixa", "mais alta", "é a menor desde"),
    }[pid]
    sujeito, alto, baixo, recorde = frases
    if f["recorde_ruim"]:
        rot, txt = "Nenhuma", f"{sujeito} {recorde} {desde}, quando começa a série."
    elif f["recorde_bom"]:
        rot, txt = "Muita", (f"{sujeito} está no {'maior' if pid == 'renda' else 'menor'} valor desde {desde}, "
                             "quando começa a série.")
    elif p >= 90:
        rot, txt = "Quase nenhuma", f"{sujeito} está {alto} que em {p}% dos meses desde {desde}."
    elif p >= 70:
        rot, txt = "Pouca", f"{sujeito} está {alto} que em {p}% dos meses desde {desde}."
    elif p > 30:
        rot, txt = "Média", f"{sujeito} está no meio do que o Brasil viu desde {desde}."
    else:
        rot, txt = "Muita", f"{sujeito} está {baixo} que em {100 - p}% dos meses desde {desde}."
    if pid == "juro":
        txt = txt.replace("a Selic está", f"a Selic dá {num(f['valor'])}% ao ano e está").replace(
            "a Selic está no meio", f"a Selic dá {num(f['valor'])}% ao ano, no meio")
    if pid == "inflacao" and teto is not None and f["valor"] > teto:
        conj = "e" if rot in ("Nenhuma", "Quase nenhuma", "Pouca") else "mas"
        txt = txt[:-1] + f", {conj} está acima do teto da meta do Banco Central, de {num(teto)}%."
    return {"rot": rot, "texto": txt}


def _parte_ctx(x: dict, cfg: dict, hoje: str) -> dict:
    """Uma linha do topo: o nome, o que aconteceu em 3 meses, o vaivém normal, a folga e, nas linhas de Também
    acompanhamos, por que ela importa."""
    p = cfg["direcao"]
    pid, ms = x["id"], x["medidas"]
    tabela = LADO_RITMO if pid == "ritmo" else LADO_EMPREGO if pid in ("emprego", "renda", "reservas") else LADO_PRESSAO
    palavra, cls = tabela[x["lado"]]
    frases, normal = [], ""
    m = next(iter(ms.values()), None)
    if pid == "contas" and "divida" in ms and ms["divida"]["agora"] is not None:
        d = ms["divida"]
        cd = _casas(d)
        frases.append(f"A dívida do governo {_de_para(d, cd, '%')} do PIB, {_quando(d)}.")
        normal = _quanto_normal(d, " ponto", cd)
        pr = ms.get("primario")
        if pr and pr.get("agora") is not None and pr.get("antes") is not None and abs(pr["agora"] - pr["antes"]) >= 0.05:
            def gasto(v: float) -> str:
                return (f"gastou {num(v)}% do PIB a mais do que arrecadou" if v > 0
                        else f"arrecadou {num(-v)}% do PIB a mais do que gastou")
            if (pr["agora"] > 0) == (pr["antes"] > 0):
                frases.append(f"Sem contar os juros, o governo {gasto(pr['agora'])} nos 12 meses até {mes_nome(pr['ref'])}, "
                              f"contra {num(abs(pr['antes']))}% nos 12 meses até {mes_nome(pr['ref_antes'])}.")
            else:
                frases.append(f"Sem contar os juros, o governo {gasto(pr['agora'])} nos 12 meses até {mes_nome(pr['ref'])}. "
                              f"Nos 12 meses até {mes_nome(pr['ref_antes'])}, {gasto(pr['antes'])}.")
            if pr["agora"] < pr["antes"] and d["agora"] > d["antes"]:
                frases.append("A dívida sobe mesmo assim, porque os juros sobre ela pesam mais que essa melhora.")
    elif pid == "parcelas" and m and m["agora"] is not None:
        cd = _casas(m)
        frases.append(f"A parte da renda das famílias que vai para parcelas e juros {_de_para(m, cd, '%')}, {_quando(m)}.")
        normal = _quanto_normal(m, " ponto", cd)
    elif pid == "mercado" and "dolar" in ms and ms["dolar"]["agora"] is not None:
        # Fechada, a linha mostra os dois números que entram na conta; aberta, explica o juro de 10 anos e o vaivém de cada um.
        d = {**ms["dolar"], "diario": True}
        j = ms.get("juro_longo")
        j = {**j, "diario": True} if j and j.get("agora") is not None and j.get("antes") is not None else None
        dolar = f"O dólar foi de R$ {num(d['antes'], 2)} para R$ {num(d['agora'], 2)}"
        if j:
            cj = _casas(j)
            juro = f"o juro de 10 anos {_de_para(j, cj, '%')} ao ano"
            if _quando(d) == _quando(j):
                frases.append(f"{dolar}, e {juro}, {_quando(d)}.")
            else:
                frases.append(f"{dolar}, {_quando(d)}, e {juro}, {_quando(j)}.")
            frases.append("O juro de 10 anos é o que o governo paga, acima da inflação, para pegar dinheiro emprestado por uns "
                          "10 anos. Quando quem investe desconfia do Brasil, cobra mais para emprestar ao governo e troca reais "
                          "por dólar, e os dois números sobem.")
        else:
            frases.append(f"{dolar}, {_quando(d)}.")
        normal = _quanto_normal(d, "%", 1, " do dólar")
        if j:
            qj = _quanto_normal(j, " ponto", _casas(j), " do juro de 10 anos").replace("do vaivém normal de 3 meses", "do vaivém dele")
            normal = normal[:-1] + ", e " + qj[0].lower() + qj[1:]
            normal += (" Como os dois contam como uma pressão só, ela piora quando um deles piora e o outro não melhora, "
                       "e fica igual quando um piora e o outro melhora.")
        espera = [x for x in (d, j) if x and x.get("dias_seguidos") and x.get("lado_do_dia") != x.get("lado")]
        if espera:
            normal += (f" Cada um só conta quando fica {espera[0]['persiste_dias']} dias úteis seguidos do mesmo lado do vaivém, "
                       "porque um dia de susto no mercado não basta.")
    elif pid == "inflacao" and m and m["agora"] is not None:
        cd = 2 if abs(m["agora"] - p["teto_meta_inflacao"]) < 0.05 else _casas(m)  # perto do teto da meta, a segunda casa decide
        frases.append(f"Os bancos (Focus) esperam que os preços subam {num(m['agora'], cd)}% "
                      f"nos próximos 12 meses, contra {num(m['antes'], cd)}% em {mes_nome(m['ref_antes'])}.")
        normal = _quanto_normal(m, " ponto", cd)
    elif pid == "juro" and m and m["agora"] is not None:
        verbo = "subiu" if m["agora"] > m["antes"] else "caiu" if m["agora"] < m["antes"] else "ficou"
        if verbo == "ficou":
            frases.append(f"A Selic ficou em {num(m['agora'], 2)}%, {_quando(m)}.")
        else:
            frases.append(f"A Selic {verbo} de {num(m['antes'], 2)}% para {num(m['agora'], 2)}%, {_quando(m)}.")
        normal = _quanto_normal(m, " ponto", 2)
    elif pid == "ritmo" and m and m["mudanca"] is not None:
        frases.append(f"A prévia do PIB do Banco Central {'cresceu' if m['mudanca'] >= 0 else 'caiu'} {num(abs(m['mudanca']))}% "
                      f"nos 3 meses até {mes_nome(m['ref'])}, contra os 3 meses anteriores.")
        normal = _quanto_normal(m, "%")
    elif pid == "emprego" and m and m["agora"] is not None:
        cd = _casas(m)
        frases.append(f"O desemprego foi de {num(m['antes'], cd)}% no trimestre até {mes_nome(m['ref_antes'])} para "
                      f"{num(m['agora'], cd)}% no trimestre até {mes_nome(m['ref'])}.")
        normal = _quanto_normal(m, " ponto", cd)
    elif pid == "renda" and m and m["agora"] is not None and m["antes"] is not None:
        # O IBGE refaz a série inteira com os preços do último trimestre: os dois números estão nos mesmos reais.
        frases.append(f"Descontada a inflação, a renda média do trabalho foi de R$ {num(m['antes'], 0)} no trimestre até "
                      f"{mes_nome(m['ref_antes'])} para R$ {num(m['agora'], 0)} no trimestre até {mes_nome(m['ref'])}, "
                      f"nos reais de {mes_nome(m['ref'])}.")
        if m.get("corte") is not None and m.get("mudanca") is not None:
            normal = _quanto_normal(m, "%")
    elif pid == "reservas" and m and m["agora"] is not None and m["antes"] is not None:
        frases.append(f"O Banco Central tinha US$ {num(m['agora'] / 1000)} bilhões guardados em dólar em {mes_nome(m['ref'])}. "
                      f"Em {mes_nome(m['ref_antes'])}, tinha US$ {num(m['antes'] / 1000)} bilhões.")
        if m.get("corte") is not None and m.get("mudanca") is not None:
            normal = _quanto_normal(m, "%")
    if not frases:
        frases.append("Sem dado nesta atualização.")
    return {"id": pid, "nome": p["nomes"][pid], "palavra": palavra, "cls": cls, "na_soma": x["na_soma"], "lado": x["lado"],
            "frase": frases[0], "mais": frases[1:], "normal": normal,
            "folga": folga_ctx(pid, x.get("folga"), p.get("teto_meta_inflacao")),
            "importa": p["por_que_importa"].get(pid, ""), "causas": p["causas"].get(pid),
            "fora": p["nao_muda_a_placa"].get(pid), "pergunta": _pergunta_da_pressao(pid)}


def _pergunta_da_pressao(pid: str) -> dict | None:
    """O link para a página da pressão (base/perguntas), quando ela já existe; um erro na base não derruba o topo."""
    try:
        return base_site.pergunta_da_pressao(pid)
    except Exception as e:  # noqa: BLE001
        print(f"aviso: link da pressão {pid} para a página da pergunta não saiu ({e!r})")
        return None


def _divida_reais_ctx(cfg: dict, hoje: str) -> dict:
    """A parte da dívida federal em reais: um número do Tesouro por mês, posto à mão em config/modelo.json."""
    p = cfg["direcao"]
    d = p["divida_reais"]
    return {"id": "divida_reais", "nome": p["nomes"]["divida_reais"], "palavra": None, "cls": "igual", "na_soma": False,
            "frase": f"Em {mes_ano(d['ref'], com_ano=True)}, {num(d['valor'], 0)}% da dívida do governo federal era em reais.",
            "mais": [], "normal": "", "folga": None, "importa": p["por_que_importa"]["divida_reais"] + " " + d["texto_fonte"],
            "causas": p["causas"].get("divida_reais"), "fora": p["nao_muda_a_placa"]["divida_reais"]}


def ritmo_ctx(dia: str, rodada: dict, cal: dict, enc: str | None) -> dict | None:
    """O bloco do crescimento logo abaixo da placa: agora, um ano antes e a previsão dos bancos, cada número com os
    12 meses que ele cobre ("set/25–ago/26"; por extenso para quem ouve a página), tirados dos dados de cada dia."""
    b = ritmo.bloco(dia, rodada, cal)
    if not b:
        return None
    def curto(ref: str) -> str:
        return f"{MESES[int(ref[5:7]) - 1][:3]}/{ref[2:4]}"
    def periodo(j: tuple[str, str]) -> str:
        return f"{curto(j[0])}–{curto(j[1])}"
    def extenso(j: tuple[str, str]) -> str:
        # Para quem ouve a página: "set/25–ago/26" lido em voz alta não se entende.
        return f"{MESES[int(j[0][5:7]) - 1]} de {j[0][:4]} a {MESES[int(j[1][5:7]) - 1]} de {j[1][:4]}"
    seta, cls = {"acelerando": ("↑", "menos"), "desacelerando": ("↓", "mais"), "no mesmo ritmo": ("→", "igual")}[b["muda"]]
    tem_prev = b["previsao"] is not None
    return {"agora": num(b["agora"]) + "%", "antes": num(b["antes"]) + "%",
            "per_agora": periodo(b["janela"]), "per_antes": periodo(b["janela_antes"]),
            "per_prev": periodo(b["janela_previsao"]) if tem_prev else None,
            "ext_agora": extenso(b["janela"]), "ext_antes": extenso(b["janela_antes"]),
            "ext_prev": extenso(b["janela_previsao"]) if tem_prev else None,
            "previsao": num(b["previsao"]) + "%" if tem_prev else None,
            "muda": b["muda"][0].upper() + b["muda"][1:], "seta": seta, "cls": cls,
            "faixa": f"O normal desde 2004 vai de {num(b['faixa'][0])}% a {num(b['faixa'][1])}% ao ano.",
            "erro": f"A previsão é dos bancos (Focus), que erram, em média, {num(b['erro'])} ponto." if b["previsao"] is not None else "",
            "encolhe": enc}


# O artigo de cada pressão, para citá-la no meio da frase ("as contas do governo", "o juro").
ARTIGO = {"contas": "as", "parcelas": "as", "mercado": "a", "inflacao": "a", "juro": "o"}


def _e(nomes: list[str]) -> str:
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]


def mes_comparado(partes: list[dict]) -> str | None:
    """O mês com que o texto compara as cinco pressões ("se compararmos com julho"). Cada pressão compara o último dado
    dela com o de 3 meses antes, e os dados saem com atrasos diferentes (a dívida de setembro contra a de junho, a Selic
    de novembro contra a de agosto); a frase usa o mês do meio dessas comparações, e cada linha do topo diz os meses dela."""
    refs = sorted(next(iter(x["medidas"].values()))["ref_antes"][:7] for x in partes
                  if x.get("na_soma") and x.get("medidas") and next(iter(x["medidas"].values())).get("ref_antes"))
    return mes_nome(refs[len(refs) // 2]) if refs else None


def frase_pressoes(pressoes: list[dict], comparado: str | None = None) -> str:
    """O que cada pressão fez, citada pelo nome, nunca pela contagem ("quatro das cinco"), e com o mês da comparação
    ("Se compararmos com julho, pioraram as contas do governo..."), nunca "contra 3 meses antes"."""
    frases = []
    for lado in (1, -1, 0, None):
        nomes = [f"{ARTIGO.get(x['id'], 'a')} {x['nome'][0].lower()}{x['nome'][1:]}" for x in pressoes if x["lado"] == lado]
        if nomes:
            um, varios = VERBO_PRESSAO[lado]
            verbo = um if len(nomes) == 1 else varios
            # Piorou e melhorou vêm antes dos nomes ("pioraram as contas do governo e..."); "ficou igual", depois.
            frases.append(f"{verbo} {_e(nomes)}." if lado in (1, -1) else f"{_e(nomes)} {verbo}.")
    inicio = f"Se compararmos com {comparado}, " if comparado else "Desde a última comparação, "
    frases = [inicio + frases[0], *[f[0].upper() + f[1:] for f in frases[1:]]]
    for lado in (1, -1):
        if not any(x["lado"] == lado for x in pressoes):
            frases.append(f"Nenhuma pressão {VERBO_PRESSAO[lado][0]}.")
    return " ".join(frases)


def direcao_ctx(rodada: dict, cfg: dict, cal: dict) -> dict:
    """O topo da página: para que lado anda o risco, o crescimento da economia, as cinco pressões e o que mais acompanhamos."""
    d = rodada["resultado"]["direcao"]
    hoje = rodada["gerado_em"][:10]
    seta, cls, nome = ESTADO[d["estado"]]
    partes = [_parte_ctx(x, cfg, hoje) for x in d["partes"]]
    pressoes = [x for x in partes if x["na_soma"]]
    comparado = mes_comparado(d["partes"])
    conta = frase_pressoes(pressoes, comparado)
    enc = None
    if d["estado"] == "encolhendo":
        rit = next((x for x in d["partes"] if x["id"] == "ritmo"), {})
        r = (rit.get("medidas") or {}).get("ritmo") or {}
        if r.get("mudanca") is not None:
            enc = (f"A prévia do PIB do Banco Central caiu {num(abs(r['mudanca']))}% nos 3 meses até {mes_nome(r['ref'])}, "
                   "contra os 3 meses anteriores.")
            conta = enc + " " + conta
    desde = d["desde"]
    pend = None
    if d.get("pendente") and d["pendente"] != d["estado"]:
        pend = f"Pelos dados de hoje, a direção seria {d['pendente']}. Ela só muda se o mês que vem repetir."
    # Abaixo das cinco pressões, no mesmo desenho: o que não muda a placa (o ritmo vira o bloco do crescimento).
    tambem = [x for x in partes if not x["na_soma"] and x["id"] != "ritmo"
              and not (x["id"] in ("reservas", "renda") and x["frase"] == "Sem dado nesta atualização.")]
    tambem.append(_divida_reais_ctx(cfg, hoje))
    renda = next((x for x in d["partes"] if x["id"] == "renda"), {})
    renda_corte = ((renda.get("medidas") or {}).get("renda") or {}).get("corte")
    return {"estado": d["estado"], "renda_corte": renda_corte, "seta": seta, "cls": cls, "nome": nome, "palavra": d["estado"],
            "titulo": "A economia está encolhendo" if d["estado"] == "encolhendo" else f"O risco de recessão está {d['estado']}",
            "desde": f"desde {mes_ano(desde, hoje=hoje)}" if desde[:7] < hoje[:7] else "neste mês",
            "conta": conta, "comparado": comparado, "pendente": pend, "pressoes": pressoes, "tambem": tambem,
            "ritmo": ritmo_ctx(hoje, rodada, cal, enc), "ritmo_parte": next((x for x in partes if x["id"] == "ritmo"), None),
            "placa": nome, "longa": len(nome) > 8,
            # No celular, as pressões ficam atrás de um botão com a pergunta da leitora.
            "pergunta": ("Como estão as cinco pressões?" if d["estado"] == "encolhendo"
                         else f"Por que está {d['estado']}? Veja as cinco pressões")}


def gar_ctx(rodada: dict) -> dict | None:
    """A conta dos 44 países, que fica só em Como funciona: o PIB num ano ruim e em tempos normais."""
    g = rodada["resultado"].get("gar")
    if not g:
        return None
    return {"ruim": verbo_pct(g["cenario_ruim"]), "normal": verbo_pct(g["cenario_normal"])}


def svg_direcao(linha: list[dict], recessoes: list[dict]) -> str:
    """A direção mês a mês desde 2004, com as recessões e os governos. Feito para caber no celular."""
    if not linha:
        return ""
    w, x0, x1 = 360, 6, 354
    n0 = int(linha[0]["mes"][:4]) * 12 + int(linha[0]["mes"][5:7]) - 1
    n1 = int(linha[-1]["mes"][:4]) * 12 + int(linha[-1]["mes"][5:7]) - 1 + 1

    def px(m: str, fim: bool = False) -> float:
        n = int(m[:4]) * 12 + int(m[5:7]) - 1 + (1 if fim else 0)
        return x0 + (x1 - x0) * (n - n0) / max(n1 - n0, 1)

    cls = {"S": "d-s", "I": "d-i", "C": "d-c", "E": "d-e"}
    nomes = {"S": "subindo", "I": "igual", "C": "caindo", "E": "encolhendo"}
    blocos: list[dict] = []
    for x in linha:
        if blocos and blocos[-1]["estado"] == x["estado"]:
            blocos[-1]["fim"] = x["mes"]
        else:
            blocos.append({"inicio": x["mes"], "fim": x["mes"], "estado": x["estado"]})
    out = [f'<svg viewBox="0 0 {w} 150" class="linha-dir" role="img" aria-label="Direção do risco mês a mês desde '
           f'{linha[0]["mes"][:4]}, com as recessões e os governos">']
    out.append(f'<text x="{x0}" y="12" class="tl">Direção</text>')
    for b in blocos:
        a, z = px(b["inicio"]), px(b["fim"], True)
        out.append(f'<rect x="{a:.1f}" y="18" width="{max(z - a, 0.8):.1f}" height="34" class="{cls[b["estado"]]}">'
                   f'<title>{nomes[b["estado"]].capitalize()}: de {mes_nome(b["inicio"])} de {b["inicio"][:4]} a '
                   f'{mes_nome(b["fim"])} de {b["fim"][:4]}</title></rect>')
    out.append(f'<text x="{x0}" y="70" class="tl">Recessão</text>')
    for r in recessoes:
        q, a_ = r["inicio"].split("T")
        ini = f"{a_}-{(int(q) - 1) * 3 + 1:02d}"
        q2, a2 = r["fim"].split("T")
        fim = f"{a2}-{int(q2) * 3:02d}"
        if fim < linha[0]["mes"] or ini > linha[-1]["mes"]:
            continue
        a, z = px(max(ini, linha[0]["mes"])), px(min(fim, linha[-1]["mes"]), True)
        out.append(f'<rect x="{a:.1f}" y="76" width="{z - a:.1f}" height="8" class="rec"/>')
    governos = [("Lula 1 e 2", "2003-01", "2010-12"), ("Dilma", "2011-01", "2016-04"), ("Temer", "2016-05", "2018-12"),
                ("Bolsonaro", "2019-01", "2022-12"), ("Lula 3", "2023-01", "2026-12")]
    out.append(f'<text x="{x0}" y="102" class="tl">Governo</text>')
    for nome, ini, fim in governos:
        ini, fim = max(ini, linha[0]["mes"]), min(fim, linha[-1]["mes"])
        if ini > fim:
            continue
        a, z = px(ini) + 1, px(fim, True) - 1
        out.append(f'<line x1="{a:.1f}" x2="{z:.1f}" y1="108" y2="108" class="gov"/>'
                   f'<line x1="{a:.1f}" x2="{a:.1f}" y1="104" y2="112" class="gov"/>'
                   f'<text x="{(a + z) / 2:.1f}" y="124" class="tg" text-anchor="middle">{nome}</text>')
    for ano in range(int(linha[0]["mes"][:4]), int(linha[-1]["mes"][:4]) + 1, 6):
        out.append(f'<text x="{px(f"{ano}-01"):.1f}" y="144" class="tl" text-anchor="{"start" if ano == int(linha[0]["mes"][:4]) else "middle"}">{ano}</text>')
    out.append("</svg>")
    return "".join(out)


# --------------------------------------------------------------------- posts
# A assinatura de todo post escrito pelo modelo (Pedro, 1/11): sem horário, sem contagem de notícias. Desde 15/11/2026
# o texto do dia é escrito pelo ChatGPT sobre a análise do Claude (src/escrita.py), e a assinatura diz isso (Pedro,
# 30/11/2026); o texto que o Claude escreveu, antes ou num dia em que a OpenAI caiu, segue com a assinatura do Claude.
ASSINATURA = "Escrito pelo Claude, com a ajuda do Pedro."
ASSINATURA_CHATGPT = "Análise do Claude e texto do ChatGPT, com a ajuda do Pedro."


def assinatura(p: dict) -> str:
    """A assinatura do post pelo fornecedor de quem escreveu a última versão do texto: o redator da escrita
    (post.pesquisa.escrita) ou, em 15 e 16/11/2026, a redação da escrita anterior (post.pesquisa.meta)."""
    pq = p.get("pesquisa") or {}
    redator = [c for c in ((pq.get("escrita") or {}).get("chamadas") or []) if c.get("etapa") == "redator"]
    redator = redator or [m for m in pq.get("meta") or [] if isinstance(m, dict) and m.get("etapa") == "redacao"]
    return ASSINATURA_CHATGPT if redator and redator[-1].get("motor") == "codex" else ASSINATURA


def primeira_frase(texto: str) -> str:
    """A primeira frase de um parágrafo, sem a marcação do Markdown. Vai na linha de descrição da prévia do link
    (WhatsApp e busca), para quem recebe saber o fato e o porquê sem abrir a página."""
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", " ".join(texto.split())).replace("**", "")
    m = re.search(r"[.!?](?=\s+[\"“(]?[A-ZÀ-Ý])", t)
    return t[:m.end()] if m else t


def compartilhar(titulo: str, link: str) -> dict:
    """O fim de todo post (Pedro, 8/11): "Mandar no WhatsApp", que abre o WhatsApp com o título e o link, e
    "Copiar link". O link vai sem etiqueta de rastreio, porque o site não mede visitas."""
    return {"zap": "https://wa.me/?text=" + quote(f"{titulo} {SITE}{link}"), "url": f"{SITE}{link}"}


def com_links(textos: list[str], cfg: dict) -> list[Markup]:
    """Liga à Wikipédia a primeira vez de cada termo técnico (config/modelo.json, glossario) num conjunto de textos,
    para que o post não precise definir PIB, IPCA ou Selic toda vez. O resto do texto sai escapado."""
    termos = (cfg.get("glossario") or {}).get("termos", [])
    vistos: set[str] = set()
    out = []
    for t in textos:
        achados: list[tuple[int, int, str]] = []
        for g in termos:
            if g["url"] in vistos:
                continue
            m = re.search(g["rx"], t)
            if m and not any(a < m.end() and m.start() < b for a, b, _ in achados):
                achados.append((m.start(), m.end(), g["url"]))
                vistos.add(g["url"])
        partes, i = [], 0
        for a, b, u in sorted(achados):
            partes += [escape(t[i:a]), Markup('<a class="termo" href="{}" target="_blank" rel="noopener">{}</a>').format(u, t[a:b])]
            i = b
        partes.append(escape(t[i:]))
        out.append(Markup("").join(partes))
    return out


def _secoes_com_links(secoes: list[dict], cfg: dict) -> list[dict]:
    """As seções do post para a página, com os links dos termos técnicos nos parágrafos e nos itens."""
    textos = [x for s in secoes for x in [*(s.get("paragrafos") or []), *[i["texto"] for i in s.get("itens") or []]]]
    ligados = iter(com_links(textos, cfg))
    out = []
    for s in secoes:
        n = dict(s)
        if s.get("paragrafos"):
            n["paragrafos"] = [next(ligados) for _ in s["paragrafos"]]
        if s.get("itens"):
            n["itens"] = [{**i, "texto": next(ligados)} for i in s["itens"]]
        out.append(n)
    return out


def post_de(rodada: dict, cfg: dict) -> dict:
    """O post de um dia. Sem texto do LLM, sai só um título feito por código e a linha que diz que o texto não saiu."""
    dia = rodada["gerado_em"][:10]
    p = rodada.get("post") or {}
    tipo = p.get("tipo") or "dia"
    d = rodada["resultado"]["direcao"]
    secoes = []
    if p.get("ok"):
        titulo, paragrafos = p["titulo"], p["paragrafos"]
        secoes = _secoes_com_links(p.get("secoes") or [{"paragrafos": paragrafos}], cfg)
        autoria = assinatura(p)
    else:
        tipo = "dia"
        titulo = ("A economia está encolhendo" if d["estado"] == "encolhendo"
                  else f"O risco de recessão está {d['estado']}")
        paragrafos = []
        # O dia sem texto não entra na rolagem e não diz à leitora por que faltou (o site não mostra bastidor).
        autoria = None
    link = f"/{dia}/"
    ponte, fontes = None, []
    if p.get("ok") and tipo in ("dia", "pergunta") and p.get("formato") == "historia":
        try:  # o texto do dia diz de onde vêm os números logo abaixo dele
            import fundo as fundo_mod
            fontes = fundo_mod.fontes(p)
        except (KeyError, OSError, ValueError, TypeError) as e:
            print(f"aviso: as fontes do post de {dia} não foram montadas ({e!r})")
    if p.get("ok") and tipo in ("dia", "pergunta"):
        try:  # a linha que leva ao básico do assunto, logo abaixo do texto
            ponte = base_site.ponte(p, cfg, base_site.assunto_do_fato(rodada), base_site.titulo_do_fato(rodada))
        except (KeyError, OSError, ValueError, TypeError) as e:
            print(f"aviso: o link do post de {dia} para o básico não saiu ({e!r})")
    # Os textos anteriores sobre os assuntos do texto, logo abaixo dele (Pedro, 16/11/2026): o texto de hoje não repete
    # o que eles disseram e leva a eles.
    antes = []
    if p.get("ok") and tipo == "dia":
        antes = [{"url": f"/{x['data']}/", "titulo": x["titulo"], "dia": f"{int(x['data'][8:10])}/{int(x['data'][5:7])}"}
                 for x in (p.get("pesquisa") or {}).get("antes") or [] if x.get("data") and x.get("titulo")]
    # Todo post com texto ganha o compartilhar e a primeira frase na prévia; o dia sem texto, não.
    extra = {**compartilhar(titulo, link), "resumo": primeira_frase(paragrafos[0])} if p.get("ok") and paragrafos else {}
    return {"dia": dia, "data_extenso": data_extenso(dia), "titulo": titulo, "paragrafos": paragrafos, "secoes": secoes,
            "tipo": tipo, "tipo_nome": TIPOS_POST[tipo], **extra,
            "pergunta_semana": (p.get("pergunta_semana") or None) if p.get("ok") else None,
            "autoria": autoria, "direcao": d["estado"], "llm": bool(p.get("ok")),
            "link": link, "ponte": ponte, "fontes": fontes, "antes": antes}


def textos_do_editor() -> list[dict]:
    """Textos escritos à mão em editor/*.md: cabeçalho 'chave: valor', uma linha '---' e o corpo em Markdown."""
    out = []
    for arq in sorted((ROOT / "editor").glob("*.md")):
        cab, corpo = arq.read_text().split("\n---\n", 1)
        meta = {k.strip(): v.strip() for k, v in (linha.split(":", 1) for linha in cab.strip().splitlines())}
        slug = arq.stem[11:] if arq.stem[:10] == meta["data"] else arq.stem
        tipo = meta.get("tipo", "")
        abertura = next((b for b in corpo.strip().split("\n\n") if not b.lstrip().startswith(("#", "|", "-", ">", "!"))), "")
        out.append({"dia": meta["data"], "data_extenso": data_extenso(meta["data"]), "titulo": meta["titulo"],
                    "corpo_html": markdown.markdown(corpo, extensions=["tables"]), "paragrafos": [], "secoes": [],
                    "tipo": tipo, "tipo_nome": TIPOS_POST.get(tipo, ""), "autoria": meta.get("autoria"),
                    "link": f"/textos/{slug}/", "slug": slug, "palavras": len(corpo.split()),
                    **compartilhar(meta["titulo"], f"/textos/{slug}/"), "resumo": primeira_frase(abertura)})
    return sorted(out, key=lambda t: t["dia"], reverse=True)


# --------------------------------------------------------------------- dados
def dados_publicos(rodada: dict, ctx: dict) -> dict:
    res = rodada["resultado"]
    d = res["direcao"]
    g = res.get("gar") or {}
    return {
        "direcao": d["estado"], "desde": d["desde"], "pergunta": ctx["cfg"]["pergunta"], "atualizado_em": rodada["gerado_em"],
        "soma": d["soma"], "pioraram": d["apertaram"], "melhoraram": d["folgaram"],
        "partes": [{"id": x["id"], "nome": ctx["cfg"]["direcao"]["nomes"][x["id"]], "na_soma": x["na_soma"],
                    "lado": {1: "piorou", 0: "igual", -1: "melhorou", None: None}[x["lado"]],
                    "medidas": {k: {c: (round(v, 4) if isinstance(v, float) else v) for c, v in m.items()}
                                for k, m in x["medidas"].items()},
                    "folga": x.get("folga")} for x in d["partes"]],
        "pib_num_ano_ruim_12_meses": {"pct": round(g["cenario_ruim"], 2), "em_tempos_normais_pct": round(g["cenario_normal"], 2),
                                      "o_que_e": "Crescimento do PIB nos 4 trimestres seguintes ao último divulgado que tem 1 chance em 10 de ser pior (conta dos 44 países)."} if g else None,
        "pressao_noticias": {"sentido": rodada["pressao"]["sentido"],
                             "fatores": {k: v["sentido"] for k, v in rodada["pressao"]["fatores"].items()}},
    }


# ---------------------------------------------------------------------- main
def main() -> None:
    cfg = model.carregar_config()
    cal = model.carregar_calibracao()
    todas = [json.loads(p.read_text()) for p in sorted((ROOT / "runs").glob("*.json"))]
    if not todas:
        print("nenhuma rodada em runs/")
        return
    agenda = calendario.carregar()
    news = json.loads((ROOT / "config" / "newsletter.json").read_text())

    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]))
    env.filters["num"] = num
    env.filters["sinal"] = sinal

    DOCS.mkdir(exist_ok=True)
    (DOCS / "og").mkdir(exist_ok=True)
    ultima = todas[-1]
    # Um post e um link permanente por dia: a última rodada do dia.
    por_dia = {}
    for r in todas:
        por_dia[r["gerado_em"][:10]] = r
    dias = sorted(por_dia)
    # Sobra de páginas de dias que não existem mais nos registros (rodada refeita): saem do site.
    for p in DOCS.iterdir():
        if p.is_dir() and len(p.name) == 10 and p.name[4] == "-" and p.name not in por_dia:
            shutil.rmtree(p)
    for p in (DOCS / "og").glob("*.png"):
        if p.stem not in por_dia:
            p.unlink()

    posts = {d: post_de(por_dia[d], cfg) for d in dias}
    textos = textos_do_editor()
    # Todos os posts numa fila só, do mais novo ao mais antigo: os do dia e os escritos à mão, cada um na sua data.
    # No mesmo dia, o post do dia vem antes do texto à mão (a ordenação é estável).
    fila = sorted([{**posts[d], "id": d} for d in dias if posts[d]["llm"]]
                  + [{**t, "id": f"textos-{t['slug']}"} for t in textos],
                  key=lambda x: x["dia"], reverse=True)
    pos_fila = {x["id"]: i for i, x in enumerate(fila)}
    # O retrato mais novo também fica no cartão "Comece por aqui", no topo da página principal.
    retrato = next((t for t in textos if t["tipo"] == "retrato"), None)

    try:  # o menu Perguntas do cabeçalho; um erro na base não derruba a atualização do dia
        menu_perguntas = base_site.menu(cfg)
    except (KeyError, OSError, ValueError, TypeError) as e:
        menu_perguntas = []
        print(f"aviso: o menu Perguntas não saiu ({e!r})")

    def continua(depois: str) -> dict | None:
        """O que vem depois de um post na rolagem: o id do último já na página e o link do próximo, para quem não tem JavaScript."""
        if depois not in pos_fila:
            return None
        i = pos_fila[depois] + 1
        return {"depois": depois, "link": fila[i]["link"]} if i < len(fila) else None
    def contexto(dia: str, r: dict, permalink: bool) -> dict:
        base = f"/{dia}/" if permalink else "/"
        return {"cfg": cfg, "cal": cal, "site": SITE, "dia": dia, "permalink": permalink,
                "dir": direcao_ctx(r, cfg, cal), "gar": gar_ctx(r), "post": posts[dia],
                "teste": (cal.get("direcao") or {}).get("teste") or {},
                "linha_svg": svg_direcao(r["resultado"]["direcao"].get("linha", []), cal.get("recessoes", [])),
                "data_titulo": f"{int(dia[8:10])} de {MESES[int(dia[5:7]) - 1]}",
                "datas": calendario.janela(agenda, dt.date.fromisoformat(dia)), "jornais": JORNAIS,
                "hora": hora(r["gerado_em"]), "atualizado_iso": r["gerado_em"],
                "link_inicio": base, "link_nota": "/nota/", "continua": continua(dia),
                "data_curta": data_curta, "data_extenso": data_extenso, "mes_ano": mes_ano,
                "og_url": f"{SITE}/og/{dia}.png", "dia_mes": dia_mes, "menu_perguntas": menu_perguntas,
                "news": news}

    abas = {"index.html": "inicio", "causas.html": "causas", "nota.html": "nota", "pergunta.html": "perguntas"}

    def gravar(caminho: Path, tpl: str, ctx: dict, canonical: str) -> None:
        caminho.mkdir(parents=True, exist_ok=True)
        html = env.get_template(tpl).render(**{"aba": abas.get(tpl), **ctx}, canonical=canonical)
        # No celular, o "R$" não fica no fim de uma linha e o número no começo da outra.
        (caminho / "index.html").write_text(re.sub(r"\b(R|US)\$ (?=\d)", "\\1$\u00a0", html))

    def desviar(caminho: Path, destino: str) -> None:
        """Endereço antigo que agora leva a outra página."""
        caminho.mkdir(parents=True, exist_ok=True)
        (caminho / "index.html").write_text(
            f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Vai dar crise?</title>'
            f'<link rel="canonical" href="{SITE}{destino}"><meta name="robots" content="noindex">'
            f'<meta http-equiv="refresh" content="0; url={destino}"></head>'
            f'<body><p><a href="{destino}">Esta página mudou de lugar.</a></p></body></html>')

    for dia, r in por_dia.items():
        ctx = contexto(dia, r, True)
        og = DOCS / "og" / f"{dia}.png"
        og_image.gerar(og, {"dir": ctx["dir"], "dia": dia, "data_curta": data_curta,
                            "tipo_nome": posts[dia]["tipo_nome"] if posts[dia]["llm"] else None})
        gravar(DOCS / dia, "index.html", ctx, f"{SITE}/{dia}/")
        if dia <= ULTIMO_DIA_COM_RESUMO_E_NOTA:
            desviar(DOCS / dia / "resumo", f"/{dia}/")
            desviar(DOCS / dia / "nota", "/nota/")

    dia = ultima["gerado_em"][:10]
    ctx = contexto(dia, ultima, False)
    primeiros = fila[:POSTS_NA_PAGINA]
    gravar(DOCS, "index.html", {**ctx, "fila": primeiros, "retrato": retrato, "continua": continua(primeiros[-1]["id"])},
           f"{SITE}/")
    # Cada post também vira um pedaço de HTML, que a rolagem busca quando a leitora chega ao fim da página.
    (DOCS / "posts").mkdir(exist_ok=True)
    pedaco = env.get_template("_post.html")
    for x in fila:
        (DOCS / "posts" / f"{x['id']}.html").write_text(
            pedaco.render(post=x, permalink=False))
    for p in (DOCS / "posts").glob("*.html"):
        if p.stem not in pos_fila:
            p.unlink()
    (DOCS / "posts" / "indice.json").write_text(json.dumps([{"id": x["id"], "link": x["link"]} for x in fila],
                                                           ensure_ascii=False))
    desviar(DOCS / "resumo", "/")
    gravar(DOCS / "nota", "nota.html", ctx, f"{SITE}/nota/")
    try:
        gravar(DOCS / "causas", "causas.html", {**ctx, "og_url": f"{SITE}/causas/og.png"}, f"{SITE}/causas/")
    except (KeyError, OSError, ValueError, ZeroDivisionError) as e:  # a aba não pode derrubar a atualização do dia
        print(f"aviso: a aba /causas/ não foi refeita ({e!r})")
    for p in (DOCS / "textos").glob("*"):
        if p.is_dir() and p.name not in {t["slug"] for t in textos}:  # texto apagado de editor/: sai do site
            shutil.rmtree(p)
    for t in textos:
        gravar(DOCS / "textos" / t["slug"], "index.html",
               {**ctx, "post": t, "permalink": True, "continua": continua(f"textos-{t['slug']}")}, f"{SITE}{t['link']}")
    shutil.copy(DOCS / "og" / f"{dia}.png", DOCS / "og.png")

    try:
        perguntas = base_site.gravar(gravar, ctx, cfg, DOCS, SITE, com_links)
    except (KeyError, OSError, ValueError, TypeError) as e:  # a base não pode derrubar a atualização do dia
        perguntas = []
        print(f"aviso: as páginas de /perguntas/ não foram refeitas ({e!r})")

    # O site não liga para o código (decisão do Pedro em 8/11/2026): os links da METODOLOGIA.md para arquivos do
    # repositório viram só o nome do arquivo.
    met_md = re.sub(r"\[([^\]]+)\]\(https?://github\.com/[^)]*\)", r"\1", (ROOT / "METODOLOGIA.md").read_text())
    met = ('<p class="intro-met">Esta página é para quem quer conferir ou refazer a conta, com as fórmulas e as séries. '
           'A versão curta está em <a href="/nota/">Como funciona</a>.</p>\n'
           + markdown.markdown(met_md, extensions=["tables", "toc"]))
    gravar(DOCS / "metodologia", "pagina.html", {**ctx, "titulo": "Metodologia", "corpo": met, "og_url": f"{SITE}/og.png"},
           f"{SITE}/metodologia/")

    # O fato do dia por e-mail (src/newsletter.py): a página de inscrição, as respostas do serviço de inscrição
    # (inscricao/index.js), a de privacidade e as imagens que o e-mail usa. Até o Pedro abrir a lista
    # ("inscricao_aberta" em config/newsletter.json), a página de inscrição fica fora da busca e sem link no site.
    paginas_lista = {
        "inscricao": ("form", "Receba o fato do dia por e-mail",
                      "O fato do dia do Vai dar crise? no seu e-mail, de segunda a sábado, e a pergunta da semana aos domingos."),
        "inscricao/confira": ("confira", "Falta um passo: confira o seu e-mail", "Confirme a inscrição no e-mail que acabou de chegar."),
        "inscricao/pronto": ("pronto", "Pronto, a inscrição está confirmada", "A inscrição no fato do dia por e-mail está confirmada."),
        "inscricao/vencido": ("vencido", "Este link de confirmação venceu", "O link de confirmação vale por dois dias."),
        "inscricao/erro": ("erro", "A inscrição não foi até o fim", "Um problema no site interrompeu o pedido de inscrição."),
        "privacidade": ("privacidade", "Privacidade", "O que o Vai dar crise? guarda de quem lê e de quem recebe o fato do dia por e-mail."),
    }
    # A página de inscrição liga para o último fato do dia com texto, para a pessoa ver o que vai receber.
    d_ex = next((d for d in reversed(dias) if posts[d]["llm"] and posts[d]["tipo"] == "dia"), None)
    exemplo = ({"link": posts[d_ex]["link"], "titulo": posts[d_ex]["titulo"],
                "data": f"{int(d_ex[8:10])} de {MESES[int(d_ex[5:7]) - 1]}"} if d_ex else None)
    for pasta, (pg, titulo, descricao) in paginas_lista.items():
        fora_da_busca = pg not in ("form", "privacidade") or (pg == "form" and not news.get("inscricao_aberta"))
        gravar(DOCS / pasta, "inscricao.html", {**ctx, "pg": pg, "titulo": titulo, "descricao": descricao,
                                                 "noindex": fora_da_busca, "og_url": f"{SITE}/og.png",
                                                 "exemplo": exemplo},
               f"{SITE}/{pasta}/")
    try:
        import newsletter  # aqui dentro: o newsletter.py importa este arquivo
        newsletter.imagens(DOCS / "email")
    except (OSError, ValueError, ImportError) as e:  # as imagens do e-mail não podem derrubar a atualização do dia
        print(f"aviso: as imagens do e-mail não foram refeitas ({e!r})")

    publico = dados_publicos(ultima, ctx)
    publico["post_do_dia"] = {"tipo": posts[dia]["tipo_nome"], "titulo": posts[dia]["titulo"], "url": f"{SITE}/{dia}/",
                              "escrito_por_llm": posts[dia]["llm"]}
    (DOCS / "data.json").write_text(json.dumps(publico, ensure_ascii=False, indent=1))
    (DOCS / "historico.json").write_text(json.dumps(
        [{"id": r["id"], "gerado_em": r["gerado_em"], "direcao": r["resultado"]["direcao"]["estado"],
          "desde": r["resultado"]["direcao"]["desde"]} for r in todas],
        ensure_ascii=False, indent=1))
    (DOCS / "CNAME").write_text("vaidarcrise.com.br")
    (DOCS / ".nojekyll").touch()
    (DOCS / "robots.txt").write_text(f"User-agent: *\nAllow: /\nDisallow: /posts/\nSitemap: {SITE}/sitemap.xml\n")
    urls = [f"{SITE}/", f"{SITE}/causas/", f"{SITE}/nota/", f"{SITE}/metodologia/", f"{SITE}/privacidade/"] \
        + ([f"{SITE}/inscricao/"] if news.get("inscricao_aberta") else []) \
        + [f"{SITE}/{d}/" for d in dias] + [f"{SITE}{t['link']}" for t in textos] + [f"{SITE}{u}" for u in perguntas]
    (DOCS / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                      + "\n".join(f"<url><loc>{u}</loc></url>" for u in urls) + "\n</urlset>\n")
    print(f"site gerado em {DOCS} (direção: {ctx['dir']['estado']} {ctx['dir']['desde']})")


if __name__ == "__main__":
    main()
