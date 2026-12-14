"""
Agregador de notícias tributárias.

O que faz, em ordem:
  1. COLETA   - lê cada fonte de fontes.py (feed RSS ou página de listagem).
  2. FILTRA   - guarda só o que é tributário (palavras de fontes.py).
  3. GUARDA   - salva no banco noticias.db (SQLite); o mesmo link nunca entra duas vezes.
  4. AGRUPA   - junta em uma PAUTA as matérias de sites diferentes sobre o mesmo fato.
  5. LIGA     - junta pautas que citam a mesma norma ou processo (MP 1.399, Tema 1.348...)
                em um DOSSIÊ, a linha do tempo daquele assunto.
  6. PUBLICA  - grava noticias.json, que a página do site lê.

Uso:
  python agregador.py                    coleta tudo e gera noticias.json
  python agregador.py --testar-fontes    só diz quais fontes respondem
  python agregador.py --so-gerar         não coleta; regera o JSON com o que já está no banco
  python agregador.py --importar x.json  coloca matérias de um arquivo no banco (testes)

Dependências: pip install feedparser requests beautifulsoup4
"""
import argparse, hashlib, json, math, os, re, sqlite3, sys, time, unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

from fontes import FONTES, PALAVRAS_TRIBUTARIAS, PALAVRAS_EXCLUIR
from ia import IA, prompt_pauta, prompt_tema, ler_ficha
try:
    from fontes import YOUTUBE
except ImportError:
    YOUTUBE = []
try:
    from fontes import REVISTAS
except ImportError:
    REVISTAS = []

BASE = Path(__file__).resolve().parent
BANCO = BASE / "noticias.db"
UA = {"User-Agent": "Mozilla/5.0 (agregador pessoal de noticias tributarias; uso nao comercial)"}

JANELA_DIAS = 4        # matérias a mais de 4 dias de distância não viram a mesma pauta
LIMIAR_TEXTO = 0.42    # semelhança de texto que basta sozinha
LIMIAR_COM_ID = 0.15   # semelhança mínima quando as duas citam o mesmo ato/processo específico
LIMIAR_LEI_AMPLA = 0.30  # leis amplas (LC 214, EC 132...) aparecem em muita coisa: exigem mais texto
AMPLAS = {"lc", "ec", "lei"}
DIAS_NO_SITE = 30      # quantos dias de pautas vão para o JSON
DIAS_DOSSIE = 365      # quanto tempo para trás um dossiê olha

# ------------------------------------------------------------------ texto

def normalizar(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t.lower()).strip()

def limpar_html(t):
    t = re.sub(r"<[^>]+>", " ", t or "")
    t = re.sub(r"&nbsp;|&#160;", " ", t)
    return re.sub(r"\s+", " ", t).strip()

PARADAS = set("""a o as os um uma uns umas de do da dos das em no na nos nas por pelo pela pelos pelas
para com sem sob sobre entre ate apos e ou que se ao aos a's como mais menos ja nao sim foi sao ser
esta este essa esse isso isto ele ela eles elas seu sua seus suas tem ter terao sera deve devem pode
podem diz afirma segundo apos quarta quinta sexta segunda terca sabado domingo feira nesta neste
dia dias ano anos novo nova novos novas sobre partir caso casos""".split())

SIGLAS_CURTAS = {"stf", "stj", "iss", "ibs", "cbs", "ipi", "pis", "irpj", "irpf", "csll", "itbi",
                 "carf", "pgfn", "pec", "plp", "cae", "ccj", "mp", "lc"}

SINONIMOS = [  # nomes por extenso viram a sigla, para "CBS" e "Contribuição sobre Bens e Serviços" baterem
    (r"contribuicao (social )?sobre bens e servicos", "cbs"), (r"imposto sobre bens e servicos", "ibs"),
    (r"comite gestor( do ibs)?", "cgibs"), (r"medida provisoria", "mp"), (r"lei complementar", "lc"),
    (r"supremo tribunal federal|\bsupremo\b", "stf"), (r"superior tribunal de justica", "stj"),
    (r"procuradoria-geral da fazenda nacional", "pgfn"), (r"comissao de assuntos economicos", "cae"),
    (r"imposto do pecado", "imposto seletivo"),
]

def tokens(t):
    n = normalizar(t)
    for padrao, sigla in SINONIMOS:
        n = re.sub(padrao, sigla, n)
    for p in re.findall(r"[a-z0-9]+(?:,\d+)?", n):
        if "," in p or re.fullmatch(r"20[2-3]\d", p):
            yield p                      # 10,5 / 2027: números que identificam o fato
            continue
        if p in PARADAS or p.isdigit():
            continue
        if len(p) < 4 and p not in SIGLAS_CURTAS:
            continue
        yield p[:6]          # radical simples: regulamento/regulamentos -> regula

# ------------------------------------------------- normas e processos citados

ALIAS = {"lei complementar": "LC", "lc": "LC", "lei": "Lei", "decreto": "Decreto",
         "medida provisoria": "MP", "mp": "MP", "pec": "PEC", "plp": "PLP", "pl": "PL",
         "emenda constitucional": "EC", "ec": "EC", "instrucao normativa": "IN", "in": "IN",
         "resolucao cgibs": "Resolução CGIBS", "portaria conjunta": "Portaria Conjunta",
         "portaria": "Portaria", "ato conjunto": "Ato Conjunto", "solucao de consulta": "Solução de Consulta",
         "tema": "Tema", "adi": "ADI", "adin": "ADI", "adc": "ADC", "adpf": "ADPF",
         "re": "RE", "are": "ARE", "resp": "REsp", "aresp": "AREsp", "eresp": "EREsp"}

RE_NORMA = re.compile(
    r"\b(lei complementar|medida provisoria|emenda constitucional|instrucao normativa|resolucao cgibs|"
    r"portaria conjunta|ato conjunto|solucao de consulta|decreto|portaria|lei|lc|mp|pec|plp|pl|ec|in|"
    r"tema|adin|adi|adc|adpf|aresp|eresp|resp|are|re)"
    r"(?:\s+(?:rfb/pgfn(?:/mf)?|cosit|de repercussao geral))?"
    r"\s*(?:n\.?o?\.?\s*)?(\d{1,3}(?:\.\d{3})*|\d+)(?:\s*/\s*(\d{2,4}))?\b")

def citacoes(texto):
    """Devolve {chave: rótulo}. Ex.: {'mp 1399': 'MP 1.399/2026'}"""
    achou = {}
    for tipo, num, ano in RE_NORMA.findall(normalizar(texto)):
        n = num.replace(".", "")
        if tipo in ("re", "are", "resp", "aresp") and len(n) < 5:
            continue                      # "re 2" etc. é ruído
        if tipo in ("lei", "in", "pl", "ec") and len(n) < 2:
            continue
        sigla = ALIAS[tipo]
        rot_num = f"{int(n):,}".replace(",", ".")
        if ano:
            ano = ano if len(ano) == 4 else ("20" + ano)
        rotulo = f"{sigla} {rot_num}" + (f"/{ano}" if ano else "")
        chave = f"{sigla.lower()} {n}"
        if chave not in achou or ano:     # prefere a forma com ano
            achou[chave] = rotulo
    return achou

# -------------------------------------------------------------- classificação

EDITORIAS = [
    ("STF", r"\bstf\b|supremo tribunal|\bsupremo\b|repercussao geral|sumula vinculante"),
    ("STJ", r"\bstj\b|superior tribunal de justica|repetitivo"),
    ("Contencioso administrativo", r"\bcarf\b|\btit\b|camara superior de recursos|conselho de contribuintes"),
    ("Legislativo", r"\bsenado\b|camara dos deputados|\bdeputados\b|\bcae\b|\bccj\b|\bpec\b|\bplp\b|projeto de lei|congresso"),
    ("Normas e Fisco", r"decreto|medida provisoria|\bmp\b|instrucao normativa|portaria|resolucao|ato conjunto|receita federal|\bpgfn\b|"
                      r"\bcgibs\b|comite gestor|solucao de consulta|sefaz|procuradoria"),
]
RE_REFORMA = re.compile(r"\bibs\b|\bcbs\b|imposto seletivo|\bcgibs\b|comite gestor|reforma tributaria|"
                        r"lc 214|lei complementar 214|split payment|\bdere\b|\bec 132\b|emenda constitucional 132")

def editoria(texto):
    n = normalizar(texto)
    for nome, padrao in EDITORIAS:
        if re.search(padrao, n):
            return nome
    return "Mercado e setores"

def eh_tributaria(texto):
    n = " " + normalizar(texto) + " "
    if any(x in n for x in PALAVRAS_EXCLUIR):
        return False
    return any(p in n for p in PALAVRAS_TRIBUTARIAS)

# ------------------------------------------------------------------- coleta

MESES = {m: i for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split(), 1)}

def data_pela_url(url):
    m = re.search(r"/(\d{4})-([a-z]{3})-(\d{2})/", url)          # Conjur: /2026-dez-10/
    if m and m.group(2) in MESES:
        return datetime(int(m.group(1)), MESES[m.group(2)], int(m.group(3)), 12, tzinfo=timezone.utc)
    m = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)             # Senado: /2026/12/09/
    if m:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, tzinfo=timezone.utc)
    return None

def ler_metadados(sessao, url):
    """Abre a matéria e pega data e descrição curta das meta tags (og:description etc.)."""
    from bs4 import BeautifulSoup
    try:
        r = sessao.get(url, headers=UA, timeout=20)
        s = BeautifulSoup(r.text, "html.parser")
    except Exception:
        return None, ""
    def meta(*nomes):
        for n in nomes:
            t = s.find("meta", attrs={"property": n}) or s.find("meta", attrs={"name": n})
            if t and t.get("content"):
                return t["content"].strip()
        return ""
    bruta = meta("article:published_time", "og:article:published_time", "date", "DC.date.issued")
    data = None
    if bruta:
        try:
            data = datetime.fromisoformat(bruta.replace("Z", "+00:00"))
        except ValueError:
            pass
    return data, meta("og:description", "description")

def coletar_rss(sessao, f):
    import feedparser
    r = sessao.get(f["url"], headers=UA, timeout=25)
    r.raise_for_status()
    saida = []
    for e in feedparser.parse(r.content).entries:
        quando = e.get("published_parsed") or e.get("updated_parsed")
        saida.append({
            "url": e.get("link", ""), "titulo": limpar_html(e.get("title", "")),
            "resumo": limpar_html(e.get("summary", ""))[:600],
            "data": datetime(*quando[:6], tzinfo=timezone.utc) if quando else None,
        })
    return saida

def coletar_html(sessao, f, ja_tenho, max_novas=30):
    from bs4 import BeautifulSoup
    r = sessao.get(f["url"], headers=UA, timeout=25)
    r.raise_for_status()
    s = BeautifulSoup(r.text, "html.parser")
    vistos, saida = set(), []
    for a in s.find_all("a", href=True):
        url = urljoin(f["url"], a["href"]).split("#")[0].split("?")[0]
        titulo = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if url in vistos or not re.search(f["padrao"], url) or len(titulo) < 25:
            continue
        vistos.add(url)
        item = {"url": url, "titulo": titulo, "resumo": "", "data": data_pela_url(url)}
        if url not in ja_tenho and len(saida) < max_novas:
            data, desc = ler_metadados(sessao, url)
            item["data"] = item["data"] or data
            item["resumo"] = desc[:600]
            time.sleep(1)                   # educação com o site
        saida.append(item)
    return saida

# ------------------------------------------------------------------- banco

def abrir_banco():
    db = sqlite3.connect(BANCO)
    db.execute("""CREATE TABLE IF NOT EXISTS itens(
        url TEXT PRIMARY KEY, fonte TEXT, categoria TEXT, peso INT,
        titulo TEXT, resumo TEXT, data TEXT, coletado_em TEXT)""")
    return db

def guardar(db, fonte, itens):
    novos = 0
    agora = datetime.now(timezone.utc)
    for it in itens:
        if not it["url"] or not it["titulo"]:
            continue
        if fonte.get("so_secao") and not any(sec in it["url"] for sec in fonte["so_secao"]):
            continue
        if fonte.get("filtrar", True) and not eh_tributaria(it["titulo"] + " " + it["resumo"]):
            continue
        data = (it["data"] or agora).isoformat()
        cur = db.execute("INSERT OR IGNORE INTO itens VALUES (?,?,?,?,?,?,?,?)",
                         (it["url"], fonte["nome"], fonte["categoria"], fonte["peso"],
                          it["titulo"], it["resumo"], data, agora.isoformat()))
        novos += cur.rowcount
    db.commit()
    return novos

def coletar_tudo(db, so_testar=False):
    import requests
    sessao = requests.Session()
    ja_tenho = {u for (u,) in db.execute("SELECT url FROM itens")}
    for f in FONTES:
        try:
            itens = coletar_rss(sessao, f) if f["tipo"] == "rss" else coletar_html(sessao, f, ja_tenho, 0 if so_testar else 30)
            if so_testar:
                print(f"OK   {f['nome']:<22} {len(itens):>3} links encontrados")
            else:
                print(f"{f['nome']:<22} {len(itens):>3} lidas, {guardar(db, f, itens):>3} novas tributárias")
        except Exception as e:
            print(f"FALHA {f['nome']:<21} {type(e).__name__}: {str(e)[:90]}")
    for c in YOUTUBE:
        f = {"nome": c["nome"], "categoria": "video", "peso": 1, "filtrar": c.get("filtrar", True)}
        try:
            itens = coletar_youtube(sessao, db, c)
            if so_testar:
                print(f"OK   {c['nome']:<22} {len(itens):>3} vídeos no feed")
            else:
                print(f"{c['nome']:<22} {len(itens):>3} vídeos, {guardar(db, f, itens):>3} novos")
        except Exception as e:
            print(f"FALHA {c['nome']:<21} {type(e).__name__}: {str(e)[:90]}")
    for rev in REVISTAS:
        try:
            n, apagados = coletar_revista(sessao, db, rev, so_testar)
            print(f"{rev['sigla']:<22} {n:>3} artigos lidos" + (f", {apagados} removidos" if apagados else ""))
        except Exception as e:
            print(f"FALHA {rev['sigla']:<21} {type(e).__name__}: {str(e)[:90]}")

# --------------------------------------------------------- revistas (OAI-PMH)
NS = {"oai": "http://www.openarchives.org/OAI/2.0/", "dc": "http://purl.org/dc/elements/1.1/",
      "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/"}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
RE_NAO_ARTIGO = re.compile(r"^(carta d[oa]s? editor|expediente|sum[aá]rio|editorial|errata)", re.I)

def _pt(elems):
    """Entre versões em várias línguas, prefere a em português."""
    textos = [(e.get(XML_LANG) or "", (e.text or "").strip()) for e in elems if (e.text or "").strip()]
    for lang, t in textos:
        if lang.lower().startswith("pt"):
            return t
    return textos[0][1] if textos else ""

def ler_oai(conteudo, base_artigo):
    """Lê uma página de ListRecords. Devolve (artigos, urls_apagadas, resumptionToken)."""
    import xml.etree.ElementTree as ET
    raiz = ET.fromstring(conteudo)
    erro = raiz.find("oai:error", NS)
    if erro is not None:
        if erro.get("code") == "noRecordsMatch":
            return [], [], None
        raise ValueError(f"OAI: {erro.get('code')} {erro.text}")
    artigos, apagados = [], []
    for rec in raiz.iterfind(".//oai:record", NS):
        cab = rec.find("oai:header", NS)
        ident = cab.findtext("oai:identifier", "", NS)
        num = ident.rsplit("/", 1)[-1]
        if cab.get("status") == "deleted":
            apagados.append(base_artigo + num)
            continue
        dc = rec.find(".//oai_dc:dc", NS)
        if dc is None:
            continue
        titulo = _pt(dc.findall("dc:title", NS))
        if not titulo or RE_NAO_ARTIGO.search(titulo):
            continue
        url = next((e.text.strip() for e in dc.findall("dc:identifier", NS)
                    if e.text and "/article/view/" in e.text), base_artigo + num)
        fonte = _pt(dc.findall("dc:source", NS))              # "Revista ...; v. 63 (2026); 25-51"
        partes = [x.strip() for x in fonte.split(";")]
        palavras = []
        for e in dc.findall("dc:subject", NS):
            if (e.get(XML_LANG) or "pt").lower().startswith("pt"):
                palavras += [x.strip() for x in re.split(r"[;,]", e.text or "") if x.strip()]
        artigos.append({
            "url": url, "titulo": titulo,
            "autores": [e.text.strip() for e in dc.findall("dc:creator", NS) if e.text and e.text.strip()],
            "resumo": limpar_html(_pt(dc.findall("dc:description", NS))),
            "palavras": list(dict.fromkeys(palavras))[:10],
            "data": (dc.findtext("dc:date", "", NS) or "")[:10],
            "edicao": partes[1] if len(partes) > 1 else "",
            "paginas": partes[2] if len(partes) > 2 else "",
        })
    tok = raiz.find(".//oai:resumptionToken", NS)
    token = tok.text.strip() if tok is not None and tok.text and tok.text.strip() else None
    return artigos, apagados, token

def abrir_tabelas_artigos(db):
    db.execute("""CREATE TABLE IF NOT EXISTS artigos(url TEXT PRIMARY KEY, revista TEXT, titulo TEXT,
        autores TEXT, resumo TEXT, palavras TEXT, data TEXT, edicao TEXT, paginas TEXT, colhido_em TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS colheitas(revista TEXT PRIMARY KEY, ultima TEXT)")

def guardar_artigos(db, sigla, artigos, apagados):
    agora = datetime.now(timezone.utc).isoformat()
    for a in artigos:
        db.execute("INSERT OR REPLACE INTO artigos VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (a["url"], sigla, a["titulo"], json.dumps(a["autores"], ensure_ascii=False), a["resumo"],
                    json.dumps(a["palavras"], ensure_ascii=False), a["data"], a["edicao"], a["paginas"], agora))
    for u in apagados:
        db.execute("DELETE FROM artigos WHERE url=?", (u,))
    db.commit()

def coletar_revista(sessao, db, rev, so_testar=False):
    """Colheita OAI-PMH. Na 1ª vez traz o acervo todo; depois, só o que mudou desde a última colheita."""
    abrir_tabelas_artigos(db)
    base = rev["oai"].rsplit("/oai", 1)[0] + "/article/view/"
    linha = db.execute("SELECT ultima FROM colheitas WHERE revista=?", (rev["sigla"],)).fetchone()
    params = {"verb": "ListRecords", "metadataPrefix": "oai_dc"}
    if linha:
        params["from"] = linha[0]
    hoje = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    total = apag = 0
    while True:
        r = sessao.get(rev["oai"], params=params, headers=UA, timeout=60)
        r.raise_for_status()
        artigos, apagados, token = ler_oai(r.content, base)
        total += len(artigos); apag += len(apagados)
        if so_testar:
            return total, apag
        guardar_artigos(db, rev["sigla"], artigos, apagados)
        if not token:
            break
        params = {"verb": "ListRecords", "resumptionToken": token}
        time.sleep(1)
    db.execute("INSERT OR REPLACE INTO colheitas VALUES (?,?)", (rev["sigla"], hoje))
    db.commit()
    return total, apag

def gerar_artigos(db):
    abrir_tabelas_artigos(db)
    cols = ["url", "revista", "titulo", "autores", "resumo", "palavras", "data", "edicao", "paginas"]
    saida = []
    for linha in db.execute(f"SELECT {','.join(cols)} FROM artigos ORDER BY data DESC, url DESC"):
        a = dict(zip(cols, linha))
        a["autores"] = json.loads(a["autores"] or "[]")
        a["palavras"] = json.loads(a["palavras"] or "[]")
        res = a["resumo"] or ""
        a["resumo"] = res if len(res) <= 300 else res[:300].rsplit(" ", 1)[0] + "…"
        cit = citacoes(a["titulo"] + " " + res + " " + " ".join(a["palavras"]))
        a["chaves"], a["citacoes"] = sorted(cit), sorted(cit.values())
        a["id"] = hashlib.sha1(a["url"].encode()).hexdigest()[:10]
        saida.append(a)
    return saida

# ------------------------------------------------------------------ YouTube
YT = {**UA, "Accept-Language": "pt-BR,pt;q=0.9", "Cookie": "CONSENT=YES+1; SOCS=CAI"}

def id_do_canal(sessao, db, handle):
    """Descobre o ID (UC...) a partir do @ e guarda no banco para não perguntar de novo."""
    db.execute("CREATE TABLE IF NOT EXISTS canais(handle TEXT PRIMARY KEY, channel_id TEXT)")
    linha = db.execute("SELECT channel_id FROM canais WHERE handle=?", (handle,)).fetchone()
    if linha:
        return linha[0]
    html = sessao.get(f"https://www.youtube.com/@{handle}", headers=YT, timeout=25).text
    for padrao in (r'"externalId":"(UC[\w-]{22})"', r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"',
                   r'"browseId":"(UC[\w-]{22})"'):
        m = re.search(padrao, html)
        if m:
            db.execute("INSERT OR REPLACE INTO canais VALUES (?,?)", (handle, m.group(1)))
            db.commit()
            return m.group(1)
    raise ValueError(f"não achei o ID do canal @{handle}")

def coletar_youtube(sessao, db, canal):
    import feedparser
    cid = id_do_canal(sessao, db, canal["handle"])
    r = sessao.get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", headers=YT, timeout=25)
    r.raise_for_status()
    saida = []
    for e in feedparser.parse(r.content).entries:
        quando = e.get("published_parsed")
        desc = e.get("media_description") or e.get("summary") or ""
        saida.append({"url": e.get("link", ""), "titulo": limpar_html(e.get("title", "")),
                      "resumo": limpar_html(desc)[:600],
                      "data": datetime(*quando[:6], tzinfo=timezone.utc) if quando else None})
    return saida

# ------------------------------------------------------------- agrupamento

def similaridade_textos(docs):
    """TF-IDF + cosseno, sem bibliotecas externas. Título conta em dobro."""
    vets = []
    df = Counter()
    for d in docs:
        c = Counter(list(tokens(d["titulo"])) * 2 + list(tokens(d["resumo"])))
        vets.append(c)
        df.update(c.keys())
    n = len(docs)
    pesados = []
    for c in vets:
        v = {t: (1 + math.log(q)) * math.log((1 + n) / (1 + df[t])) for t, q in c.items()}
        norma = math.sqrt(sum(x * x for x in v.values())) or 1
        pesados.append({t: x / norma for t, x in v.items()})
    def cos(i, j):
        a, b = pesados[i], pesados[j]
        if len(a) > len(b):
            a, b = b, a
        return sum(x * b.get(t, 0) for t, x in a.items())
    return cos

def agrupar(itens):
    """Union-find: junta i e j se forem o mesmo fato."""
    pai = list(range(len(itens)))
    def raiz(i):
        while pai[i] != i:
            pai[i] = pai[pai[i]]
            i = pai[i]
        return i
    cos = similaridade_textos(itens)
    for it in itens:
        it["_cit"] = citacoes(it["titulo"] + " " + it["resumo"])
        it["_dt"] = datetime.fromisoformat(it["data"])
    for i in range(len(itens)):
        for j in range(i + 1, len(itens)):
            a, b = itens[i], itens[j]
            if a["url"] == b["url"] or abs((a["_dt"] - b["_dt"]).days) > JANELA_DIAS:
                continue
            comuns = set(a["_cit"]) & set(b["_cit"])
            especificas = {c for c in comuns if c.split()[0] not in AMPLAS}
            s = cos(i, j)
            if (s >= LIMIAR_TEXTO or (especificas and s >= LIMIAR_COM_ID)
                    or (comuns and s >= LIMIAR_LEI_AMPLA) or len(especificas) >= 2):
                pai[raiz(i)] = raiz(j)
    grupos = defaultdict(list)
    for i, it in enumerate(itens):
        grupos[raiz(i)].append(it)
    return list(grupos.values())

def montar_pauta(grupo):
    grupo.sort(key=lambda x: x["_dt"])
    noticias = [x for x in grupo if x["categoria"] not in ("analise", "video")]
    textos = [x for x in grupo if x["categoria"] != "video"]
    # título da pauta: fonte de maior peso entre as notícias; depois análises; vídeo só se não houver texto
    base = max(noticias or textos or grupo, key=lambda x: (x["peso"], -x["_dt"].timestamp()))
    texto = " ".join(x["titulo"] + " " + x["resumo"] for x in grupo)
    cit = {}
    for x in grupo:
        cit.update(x["_cit"])
    return {
        "id": hashlib.sha1(grupo[0]["url"].encode()).hexdigest()[:10],
        "tipo": "noticia" if noticias else ("artigo" if textos else "video"),
        "titulo": base["titulo"],
        "resumo": (base["resumo"] or next((x["resumo"] for x in grupo if x["resumo"]), ""))[:320],
        "editoria": editoria(texto),
        "reforma": bool(RE_REFORMA.search(normalizar(texto))),
        "citacoes": sorted(cit.values()),
        "_cit": cit,
        "data": grupo[0]["data"], "atualizada": grupo[-1]["data"],
        "n_fontes": len({x["fonte"] for x in grupo}),
        "itens": [{"fonte": x["fonte"], "categoria": x["categoria"], "titulo": x["titulo"],
                   "url": x["url"], "data": x["data"]} for x in grupo],
    }

def montar_dossies(pautas):
    """Pautas que citam a mesma norma/processo viram um dossiê (linha do tempo)."""
    por_chave, rotulo = defaultdict(list), {}
    for p in sorted(pautas, key=lambda p: p["data"]):
        for ch, rot in p["_cit"].items():
            por_chave[ch].append(p["id"])
            if "/" in rot or ch not in rotulo:
                rotulo[ch] = rot
    dossies = [{"chave": ch, "rotulo": rotulo[ch], "pautas": ids}
               for ch, ids in por_chave.items() if len(set(ids)) >= 2]
    return sorted(dossies, key=lambda d: -len(d["pautas"]))

def chamador_de_teste():
    """Com IA_EXEMPLOS=arquivo.json, responde com textos prontos (para testar sem chave)."""
    arq = os.environ.get("IA_EXEMPLOS")
    if not arq:
        return None
    exemplos = json.loads(Path(arq).read_text(encoding="utf-8"))
    def responder(prompt):
        for trecho, texto in exemplos.items():
            if trecho in prompt:
                return texto
        return ""
    return responder

def aplicar_ia(db, itens, pautas, visiveis, dossies, artigos):
    ia = IA(db, chamador=chamador_de_teste(), pausa=0 if os.environ.get("IA_EXEMPLOS") else None)
    if not ia.ativa:
        print("IA: desligada (sem GEMINI_API_KEY)")
    resumos = {i["url"]: i["resumo"] for i in itens}
    por_id = {p["id"]: p for p in pautas}
    for d in dossies:                                   # 1º os temas (são poucos)
        ps = sorted((por_id[i] for i in d["pautas"] if i in por_id), key=lambda p: p["data"])
        arts = [a for a in artigos if d["chave"] in a.get("chaves", [])]
        d["n_artigos"] = len(arts)
        txt = ia.texto("tema:" + d["chave"], prompt_tema(d["rotulo"], ps, arts))
        if txt:
            d["ficha"] = ler_ficha(txt)
    candidatas = [p for p in visiveis if len({i["fonte"] for i in p["itens"] if i["categoria"] != "video"}) >= 2]
    for p in sorted(candidatas, key=lambda p: p["atualizada"], reverse=True):
        txt = ia.texto("pauta:" + p["id"], prompt_pauta(p, resumos))
        if txt:
            p["resumo_ia"] = txt
    if ia.ativa:
        print(f"IA: {ia.feitas} textos novos nesta rodada" + (f", {ia.erros} falhas" if ia.erros else ""))

def gerar_json(db, saida, dias=DIAS_NO_SITE, amostra=False):
    limite = (datetime.now(timezone.utc) - timedelta(days=DIAS_DOSSIE)).isoformat()
    cols = ["url", "fonte", "categoria", "peso", "titulo", "resumo", "data"]
    itens = [dict(zip(cols, r)) for r in db.execute(
        f"SELECT {','.join(cols)} FROM itens WHERE data >= ? ORDER BY data", (limite,))]
    pautas = [montar_pauta(g) for g in agrupar(itens)]
    pautas.sort(key=lambda p: (p["atualizada"], p["n_fontes"]), reverse=True)
    dossies = montar_dossies(pautas)
    corte = (datetime.now(timezone.utc) - timedelta(days=dias)).isoformat()
    visiveis = [p for p in pautas if p["atualizada"] >= corte]
    artigos = gerar_artigos(db)
    aplicar_ia(db, itens, pautas, visiveis, dossies, artigos)
    for p in pautas:
        p.pop("_cit", None)
    dados = {"gerado_em": datetime.now(timezone.utc).isoformat(), "amostra": amostra,
             "fontes": sorted({f["nome"] for f in FONTES}),
             "pautas": visiveis,
             "historico": [p for p in pautas if p["atualizada"] < corte],   # para os dossiês
             "dossies": dossies}
    Path(saida).parent.mkdir(parents=True, exist_ok=True)
    Path(saida).write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    Path(saida).with_name("artigos.json").write_text(json.dumps(artigos, ensure_ascii=False), encoding="utf-8")
    print(f"{len(artigos)} artigos -> {Path(saida).with_name('artigos.json')}")
    modelo = BASE / "site" / "modelo.html"
    if modelo.exists():                       # página estática pronta, com os dados dentro
        embutido = json.dumps(dados, ensure_ascii=False).replace("</", "<\\/")
        emb_art = json.dumps(artigos, ensure_ascii=False).replace("</", "<\\/")
        pagina = Path(saida).with_name("index.html")
        pagina.write_text(modelo.read_text(encoding="utf-8").replace("__DADOS__", embutido).replace("__ARTIGOS__", emb_art), encoding="utf-8")
        print(f"página: {pagina}")
    print(f"{len(itens)} matérias -> {len(pautas)} pautas ({len(visiveis)} no site), {len(dossies)} dossiês -> {saida}")

# --------------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--testar-fontes", action="store_true")
    ap.add_argument("--so-gerar", action="store_true")
    ap.add_argument("--importar")
    ap.add_argument("--importar-artigos")
    ap.add_argument("--dias", type=int, default=DIAS_NO_SITE)
    ap.add_argument("--saida", default=str(BASE / "publico" / "noticias.json"))
    a = ap.parse_args()
    db = abrir_banco()
    if a.testar_fontes:
        return coletar_tudo(db, so_testar=True)
    if a.importar:
        # arquivo = lista de {"fonte","categoria","peso","url","titulo","resumo","data"}
        por_fonte = defaultdict(list)
        for it in json.loads(Path(a.importar).read_text(encoding="utf-8")):
            it["data"] = datetime.fromisoformat(it["data"])
            por_fonte[(it["fonte"], it.get("categoria", "imprensa"), it.get("peso", 3))].append(it)
        for (nome, cat, peso), itens in por_fonte.items():
            guardar(db, {"nome": nome, "categoria": cat, "peso": peso}, itens)
        if a.importar_artigos:
            abrir_tabelas_artigos(db)
            for sigla, lista in json.loads(Path(a.importar_artigos).read_text(encoding="utf-8")).items():
                guardar_artigos(db, sigla, lista, [])
    elif not a.so_gerar:
        coletar_tudo(db)
    gerar_json(db, a.saida, a.dias, amostra=bool(a.importar))

if __name__ == "__main__":
    main()
