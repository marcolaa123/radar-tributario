"""
Página de cada norma ou processo citado nas notícias.

Para cada citação (ex.: "LC 214/2025"), monta:
- nome por extenso ("Lei Complementar nº 214/2025");
- link oficial: Planalto (leis, LCs, ECs, MPs, decretos) ou Câmara (PL, PLP, PEC);
- ementa oficial, baixada uma vez e guardada no banco
  (Planalto: lê a página da norma; Câmara: API de Dados Abertos);
- a lista das pautas que citam a norma.

Temas do STJ (recursos repetitivos) ganham o link da página oficial do tema; o tribunal é deduzido das notícias.
Os demais processos de tribunais (temas do STF, ADI, RE, REsp...) ficam sem link por enquanto:
os portais do STF e do STJ bloqueiam acesso automático e não deu para confirmar
o formato dos endereços.
"""
import os, re, time
from datetime import datetime, timedelta, timezone

NOMES = {"LC": "Lei Complementar", "Lei": "Lei", "EC": "Emenda Constitucional", "MP": "Medida Provisória",
         "Decreto": "Decreto", "PL": "Projeto de Lei", "PLP": "Projeto de Lei Complementar",
         "PEC": "Proposta de Emenda à Constituição", "IN": "Instrução Normativa", "Portaria": "Portaria",
         "Portaria Conjunta": "Portaria Conjunta", "Resolução CGIBS": "Resolução do Comitê Gestor do IBS",
         "Ato Conjunto": "Ato Conjunto", "Solução de Consulta": "Solução de Consulta", "Tema": "Tema",
         "ADI": "Ação Direta de Inconstitucionalidade", "ADC": "Ação Declaratória de Constitucionalidade",
         "ADPF": "Arguição de Descumprimento de Preceito Fundamental", "RE": "Recurso Extraordinário",
         "ARE": "Recurso Extraordinário com Agravo", "REsp": "Recurso Especial",
         "AREsp": "Agravo em Recurso Especial", "EREsp": "Embargos de Divergência em Recurso Especial"}
PLANALTO = "https://www.planalto.gov.br/ccivil_03"
MAX_BUSCAS = int(os.environ.get("NORMAS_MAX", "20"))
UA = {"User-Agent": "Mozilla/5.0 (agregador pessoal de noticias tributarias; uso nao comercial)"}


def partes(rotulo):
    """'LC 214/2025' -> ('LC', '214', '2025')"""
    m = re.match(r"^(.*?)\s+([\d.]+)(?:/(\d{4}))?$", rotulo.strip())
    if not m:
        return rotulo, "", ""
    return m.group(1), m.group(2), m.group(3) or ""


def nome_extenso(rotulo):
    sigla, num, ano = partes(rotulo)
    base = NOMES.get(sigla, sigla)
    if sigla == "Tema":
        return f"Tema {num}"
    return f"{base} nº {num}" + (f"/{ano}" if ano else "")


def periodo(ano):
    a = int(ano)
    if a >= 2023:
        ini = 2023 + ((a - 2023) // 4) * 4
        return f"{ini}-{ini + 3}"
    for ini, fim in ((2019, 2022), (2015, 2018), (2011, 2014), (2007, 2010), (2004, 2006)):
        if ini <= a <= fim:
            return f"{ini}-{fim}"
    return None


def link_planalto(sigla, num, ano):
    n = num.replace(".", "")
    if sigla == "LC":
        return f"{PLANALTO}/leis/lcp/lcp{n}.htm"
    if sigla == "EC":
        return f"{PLANALTO}/constituicao/emendas/emc/emc{n}.htm"
    if not ano or not periodo(ano):
        return None
    pasta = {"Lei": "lei", "Decreto": "decreto", "MP": "mpv"}.get(sigla)
    if not pasta:
        return None
    arq = {"Lei": f"l{n}", "Decreto": f"d{n}", "MP": f"mpv{n}"}[sigla]
    return f"{PLANALTO}/_ato{periodo(ano)}/{ano}/{pasta}/{arq}.htm"


RE_TITULO = re.compile(r"^(LEI COMPLEMENTAR|LEI|EMENDA CONSTITUCIONAL|DECRETO|MEDIDA PROVIS[ÓO]RIA)\s+N[º°O.]*\s*[\d.]+", re.I)
RE_PULAR = re.compile(r"mensagem de veto|produ[cç][aã]o de efeitos|texto compilado|vig[eê]ncia|^vide|convers[aã]o|regulamento|^\(", re.I)
RE_FIM = re.compile(r"^(O PRESIDENTE|A PRESIDENTA|AS MESAS|FA[ÇC]O SABER|O VICE)", re.I)


def ler_planalto(html):
    """Extrai (data por extenso, ementa) da página de uma norma no Planalto."""
    from bs4 import BeautifulSoup
    linhas = [re.sub(r"\s+", " ", l).strip() for l in BeautifulSoup(html, "html.parser").get_text("\n").split("\n")]
    linhas = [l for l in linhas if l]
    for i, l in enumerate(linhas):
        if RE_TITULO.match(l) and l.upper() == l:
            m = re.search(r",\s*DE\s+(\d{1,2}[ºO]?\s+DE\s+[A-ZÇ]+\s+DE\s+\d{4})", l, re.I)
            data = m.group(1).lower().replace("º", "") if m else ""
            for prox in linhas[i + 1:i + 15]:
                if RE_FIM.match(prox):
                    break
                if len(prox) >= 40 and not RE_PULAR.search(prox):
                    return data, prox
            return data, ""
    return "", ""


def buscar_oficial(sessao, rotulo):
    """Devolve {'link','ementa','data','fonte'} ou None."""
    sigla, num, ano = partes(rotulo)
    n = num.replace(".", "")
    if sigla in ("LC", "EC", "Lei", "Decreto", "MP"):
        url = link_planalto(sigla, num, ano)
        if not url:
            return None
        r = sessao.get(url, headers=UA, timeout=40)
        if r.status_code != 200:
            return {"link": None, "ementa": "", "data": "", "fonte": "Planalto"}
        if not r.encoding or r.encoding.lower() in ("iso-8859-1", "ascii"):
            r.encoding = r.apparent_encoding
        data, ementa = ler_planalto(r.text)
        return {"link": url, "ementa": ementa, "data": data, "fonte": "Planalto"}
    if sigla in ("PL", "PLP", "PEC") and ano:
        r = sessao.get("https://dadosabertos.camara.leg.br/api/v2/proposicoes",
                       params={"siglaTipo": sigla, "numero": n, "ano": ano}, headers={**UA, "Accept": "application/json"}, timeout=40)
        r.raise_for_status()
        dados = r.json().get("dados") or []
        if not dados:
            return {"link": None, "ementa": "", "data": "", "fonte": "Câmara"}
        d = dados[0]
        return {"link": f"https://www.camara.leg.br/propostas-legislativas/{d['id']}", "ementa": (d.get("ementa") or "").strip(),
                "data": "", "fonte": "Câmara dos Deputados"}
    return None


def tabela(db):
    db.execute("""CREATE TABLE IF NOT EXISTS normas_oficiais(chave TEXT PRIMARY KEY, link TEXT, ementa TEXT,
                  data TEXT, fonte TEXT, buscado_em TEXT, ok INT)""")


def dados_oficiais(db, sessao, chave, rotulo, cota):
    """Usa o que já está no banco; busca na fonte oficial só uma vez (ou de novo após 7 dias se falhou)."""
    tabela(db)
    linha = db.execute("SELECT link, ementa, data, fonte, buscado_em, ok FROM normas_oficiais WHERE chave=?", (chave,)).fetchone()
    agora = datetime.now(timezone.utc)
    if linha and (linha[5] or agora - datetime.fromisoformat(linha[4]) < timedelta(days=7)):
        return {"link": linha[0], "ementa": linha[1], "data": linha[2], "fonte": linha[3]}
    sigla = partes(rotulo)[0]
    fixo = {"link": link_planalto(*partes(rotulo)) if sigla in ("LC", "EC", "Lei", "Decreto", "MP") else None,
            "ementa": "", "data": "", "fonte": "Planalto" if sigla in ("LC", "EC", "Lei", "Decreto", "MP") else ""}
    if sessao is None or cota[0] <= 0 or sigla not in ("LC", "EC", "Lei", "Decreto", "MP", "PL", "PLP", "PEC"):
        return fixo
    cota[0] -= 1
    try:
        res = buscar_oficial(sessao, rotulo) or fixo
        ok = 1 if res.get("ementa") else 0
    except Exception as e:
        print(f"Normas: falhou {rotulo}: {type(e).__name__}: {str(e)[:100]} (tenta de novo na próxima rodada)")
        time.sleep(1)
        return fixo                                     # falha de conexão: não grava, tenta na próxima rodada
    db.execute("INSERT OR REPLACE INTO normas_oficiais VALUES (?,?,?,?,?,?,?)",
               (chave, res.get("link"), res.get("ementa", ""), res.get("data", ""), res.get("fonte", ""), agora.isoformat(), ok))
    db.commit()
    time.sleep(1)
    return res


def montar_normas(db, pautas, buscar=True):
    """chave -> ficha da norma, para toda norma/processo citado nas pautas."""
    sessao = None
    if buscar and not os.environ.get("NORMAS_OFFLINE"):
        import requests
        sessao = requests.Session()
    cota = [MAX_BUSCAS]
    por_chave, rotulo = {}, {}
    for p in sorted(pautas, key=lambda p: p["atualizada"], reverse=True):
        for ch, rot in p["_cit"].items():
            por_chave.setdefault(ch, []).append(p["id"])
            if ch not in rotulo or ("/" in rot and "/" not in rotulo[ch]):
                rotulo[ch] = rot
    por_id = {p["id"]: p for p in pautas}
    normas = {}
    for ch in sorted(por_chave, key=lambda c: -len(por_chave[c])):      # as mais citadas buscam primeiro
        rot = rotulo[ch]
        sigla, num, ano = partes(rot)
        of = dados_oficiais(db, sessao, ch, rot, cota)
        normas[ch] = {"chave": ch, "rotulo": rot, "sigla": sigla, "tipo": NOMES.get(sigla, sigla),
                      "nome": nome_extenso(rot), "data": of.get("data", ""), "ementa": of.get("ementa", ""),
                      "link": of.get("link"), "fonte_link": of.get("fonte", ""), "pautas": por_chave[ch]}
        if sigla == "Tema":
            trib = tribunal_do_tema([por_id[i] for i in por_chave[ch] if i in por_id])
            n = normas[ch]
            if trib == "STJ":
                n.update(nome=f"Tema {num} dos Recursos Repetitivos do STJ", tipo="Tema repetitivo (STJ)",
                         link=link_tema_stj(num), fonte_link="STJ")
            elif trib == "STF":
                n.update(nome=f"Tema {num} da Repercussão Geral do STF", tipo="Tema de repercussão geral (STF)")
    return normas


def link_tema_stj(num):
    n = re.sub(r"\D", "", str(num))
    return ("https://processo.stj.jus.br/repetitivos/temas_repetitivos/pesquisa.jsp?novaConsulta=true&tipo_pesquisa=T"
            f"&cod_tema_inicial={n}&cod_tema_final={n}")


def tribunal_do_tema(pautas):
    """STJ (recurso repetitivo) ou STF (repercussão geral), pelo que as notícias dizem; None se não der para saber."""
    stj = stf = 0
    for p in pautas:
        t = " " + _sem_acento(" ".join([p.get("titulo", ""), p.get("resumo") or ""] + [i.get("titulo", "") for i in p.get("itens", [])]).lower()) + " "
        stj += sum(t.count(x) for x in (" stj", "superior tribunal de justica", "repetitivo", "primeira secao", "1a secao", " resp "))
        stf += sum(t.count(x) for x in (" stf", "supremo", "repercussao geral", "plenario virtual", " re "))
        stj += 2 * (p.get("editoria") == "STJ"); stf += 2 * (p.get("editoria") == "STF")
    if stj > stf:
        return "STJ"
    if stf > stj:
        return "STF"
    return None


def _sem_acento(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def prompt_norma(n, pautas):
    linhas = "\n".join(f"- [{p['data'][:10]}] {p['titulo']} — {(p.get('resumo') or '')[:300]}" for p in pautas[:8])
    return (f"Você explica normas para leitores de um portal de notícias tributárias, de leigos a especialistas. "
            f"Use APENAS as informações abaixo (ementa oficial e notícias). Não use conhecimento próprio, não invente "
            f"artigos, datas, números ou efeitos que não estejam no texto. Português do Brasil, tom neutro, sem marcadores. "
            f"Na primeira vez que citar uma sigla, escreva o nome por extenso com a sigla entre parênteses.\n"
            f"Responda exatamente em 2 linhas:\n"
            f"Em linguagem simples: (2 a 3 frases sobre o que a norma é ou faz e o efeito prático, a partir da ementa; se não houver ementa, "
            f"diga o que as notícias informam sobre ela)\n"
            f"Em discussão: (1 a 2 frases sobre o que as notícias abaixo discutem a respeito dela)\n\n"
            f"Norma: {n['nome']}{(', de ' + n['data']) if n['data'] else ''}\n"
            f"Ementa oficial: {n['ementa'] or '(não disponível)'}\n\nNotícias que citam a norma:\n{linhas}")


def ler_norma_ia(txt):
    out = {}
    for chave, rot in (("simples", r"em linguagem simples"), ("discussao", r"em discuss[aã]o")):
        m = re.search(rf"^\s*{rot}\s*:\s*(.+)$", txt or "", re.I | re.M)
        if m:
            out[chave] = m.group(1).strip()
    return out
