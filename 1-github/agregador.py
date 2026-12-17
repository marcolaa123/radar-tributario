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
import argparse, hashlib, html, json, math, os, re, sqlite3, sys, time, unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

from fontes import FONTES, PALAVRAS_TRIBUTARIAS, PALAVRAS_EXCLUIR, PALAVRAS_FINANCEIRAS
from ia import IA, prompt_pauta, prompt_tema, ler_ficha
from normas import montar_normas, prompt_norma, ler_norma_ia

# Leis amplas demais para virar "tema" (aparecem em quase toda notícia da reforma).
# Continuam tendo página própria de norma.
NORMAS_AMPLAS = {"lc 214", "ec 132"}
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
ARQUIVO_DESDE = "2023-01-01"   # o site guarda (e a busca alcança) tudo desde esta data; nada mais antigo entra
FILA_POR_RODADA = 200          # quantas matérias antigas abrir por rodada, somando todas as fontes (1 s de pausa entre elas)
PAGINAS_POR_RODADA = 8         # páginas de listagem/arquivo por fonte por rodada, no histórico

# ------------------------------------------------------------------ texto

def normalizar(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t.lower()).strip()

def cortar(t, n=600):
    """Corta no limite sem quebrar palavra; termina na última frase inteira quando possível."""
    t = (t or "").strip()
    if len(t) <= n:
        return t
    t = t[:n]
    fim = max(t.rfind(". "), t.rfind("? "), t.rfind("! "))
    return t[:fim + 1] if fim > n * 0.55 else t.rsplit(" ", 1)[0].rstrip(",;: ") + "…"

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

ALIAS = {"projeto de lei complementar": "PLP", "projeto de lei": "PL", "proposta de emenda a constituicao": "PEC",
         "proposta de emenda constitucional": "PEC", "lei complementar": "LC", "lc": "LC", "lei": "Lei", "decreto": "Decreto",
         "medida provisoria": "MP", "mp": "MP", "pec": "PEC", "plp": "PLP", "pl": "PL",
         "emenda constitucional": "EC", "ec": "EC", "instrucao normativa": "IN", "in": "IN",
         "resolucao cgibs": "Resolução CGIBS", "portaria conjunta": "Portaria Conjunta",
         "portaria": "Portaria", "ato conjunto": "Ato Conjunto", "solucao de consulta": "Solução de Consulta",
         "tema": "Tema", "adi": "ADI", "adin": "ADI", "adc": "ADC", "adpf": "ADPF",
         "re": "RE", "are": "ARE", "resp": "REsp", "aresp": "AREsp", "eresp": "EREsp"}

RE_NORMA = re.compile(
    r"\b(projeto de lei complementar|projeto de lei|proposta de emenda a constituicao|proposta de emenda constitucional|"
    r"lei complementar|medida provisoria|emenda constitucional|instrucao normativa|resolucao cgibs|"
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

def _padrao_palavras(lista):
    """Termos curtos (até 5 letras) só como palavra inteira; maiores também como começo de palavra."""
    partes = [re.escape(p.strip()) + (r"(?![a-z0-9])" if len(p.strip()) <= 5 else "") for p in lista]
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(partes) + ")")
RE_TRIB = _padrao_palavras(PALAVRAS_TRIBUTARIAS)
RE_FIN = _padrao_palavras(PALAVRAS_FINANCEIRAS)

def eh_tributaria(texto):
    """Direito Tributário; Financeiro/Econômico só com pertinência tributária (ver fontes.py)."""
    n = " " + normalizar(texto) + " "
    if any(x in n for x in PALAVRAS_EXCLUIR):
        return False
    if RE_TRIB.search(n):
        return True
    return len(set(RE_FIN.findall(n))) >= 2

# ------------------------------------------------------------------- coleta

MESES = {m: i for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split(), 1)}

def data_pela_url(url):
    m = re.search(r"/(\d{4})-([a-z]{3})-(\d{2})/", url)          # Conjur: /2026-dez-10/
    if m and m.group(2) in MESES:
        return datetime(int(m.group(1)), MESES[m.group(2)], int(m.group(3)), 12, tzinfo=timezone.utc)
    m = re.search(r"/(\d{4})\.(\d{2})\.(\d{2})_", url)              # SEF/MG: /2026.12.15_
    if m:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, tzinfo=timezone.utc)
    m = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)             # Senado: /2026/12/09/
    if m:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, tzinfo=timezone.utc)
    return None

def ler_metadados(sessao, url):
    """Abre a matéria e pega data, descrição curta e imagem das meta tags (og:description, og:image etc.)."""
    p = ler_pagina(sessao, url)
    return (p["data"], p["resumo"], p["imagem"]) if p else (None, "", None)

BRT = timezone(timedelta(hours=-3))
RE_DATA_TEXTO = re.compile(r"\b(\d{1,2})/(\d{1,2})/(20\d{2})(?:\s*(?:-|–|,|às|as|\|)?\s*(\d{1,2})[:h](\d{2}))?")

def _iso(txt):
    try:
        d = datetime.fromisoformat(txt.strip().replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=BRT)
    except (ValueError, AttributeError):
        return None

def achar_data(s, meta):
    """Data de publicação da matéria, na ordem do mais confiável para o menos:
    meta tags -> dados estruturados (JSON-LD) -> <time datetime> -> data escrita no texto (08/12/2026 - 07:40)."""
    for n in ("article:published_time", "og:article:published_time", "datePublished", "publish-date", "date",
              "DC.date.issued", "dc.date", "dcterms.created", "sailthru.date", "parsely-pub-date"):
        d = _iso(meta(n))
        if d:
            return d
    t = s.find(attrs={"itemprop": "datePublished"})
    if t and (t.get("content") or t.get("datetime")):
        d = _iso(t.get("content") or t.get("datetime"))
        if d:
            return d
    for js in s.find_all("script", type="application/ld+json"):
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', js.string or js.get_text() or "")
        if m and _iso(m.group(1)):
            return _iso(m.group(1))
    t = s.find("time", attrs={"datetime": True})
    if t and _iso(t["datetime"]):
        return _iso(t["datetime"])
    # data escrita na página: procura primeiro no corpo da matéria, antes de cair no resto
    area = s.find("article") or s.find("main") or s.body or s
    for bloco in (area, s):
        texto = bloco.get_text(" ", strip=True)[:6000]
        m = RE_DATA_TEXTO.search(texto)
        if m:
            dia, mes, ano, hh, mm = m.groups()
            try:
                return datetime(int(ano), int(mes), int(dia), int(hh or 12), int(mm or 0), tzinfo=BRT)
            except ValueError:
                pass
    return None

RE_LIGA = re.compile(r"\s(a|o|as|os|e|ou|de|da|do|das|dos|em|na|no|nas|nos|ao|aos|à|às|um|uma|uns|umas|que|para|pra|por|pela|pelo|"
                     r"com|sem|sobre|entre|seu|sua|se|mais|menos|como|mas|nem|já)$", re.I)

def cortado(t):
    """O resumo veio cortado pelo site? Termina com reticências, ou para numa palavra que pede continuação ("…base de cálculo da").
    Frase completa sem ponto final (comum nos subtítulos do gov.br) NÃO conta como cortada."""
    t = (t or "").strip()
    if not t:
        return False
    if t.endswith(("...", "…", "[...]", "[…]")):
        return True
    return not re.search(r"[.!?\"”)]$", t) and bool(RE_LIGA.search(" " + t))

RE_NAO_LIDE = re.compile(r"(?i)^(foto|imagem|crédito|leia também|assine|compartilhe)|cookies?|política de privacidade|"
                         r"termos de uso|navegador|javascript|todos os direitos|newsletter|cadastre-se")

def lide(s):
    """Primeiro parágrafo de verdade da matéria (o 'lide'). Procura no corpo do texto, não em menus ou avisos."""
    d = s.select_one(".documentDescription, .description, .linha-fina, .subtitle, .g-artigo__descricao")
    if d:
        t = re.sub(r"\s+", " ", d.get_text(" ", strip=True))
        if len(t) >= 60 and not cortado(t):
            return t
    for area in [s.select_one(sel) for sel in ("[itemprop=articleBody]", "#parent-fieldname-text", "#content-core", ".entry-content",
                                                ".post-content", ".materia-conteudo", ".g-artigo__texto", "article", "main")] + [s.body]:
        if not area:
            continue
        for p in area.find_all("p"):
            t = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
            if len(t) >= 80 and not RE_DATA_TEXTO.match(t) and not RE_NAO_LIDE.search(t):
                return t
    return ""

def ler_pagina(sessao, url):
    """Abre a matéria e devolve título, data, descrição e imagem (meta tags). None se não abrir."""
    from bs4 import BeautifulSoup
    try:
        r = sessao.get(url, headers=UA, timeout=20)
        if r.status_code >= 400:
            return None
        s = BeautifulSoup(r.text, "html.parser")
    except Exception:
        return None
    def meta(*nomes):
        for n in nomes:
            t = s.find("meta", attrs={"property": n}) or s.find("meta", attrs={"name": n})
            if t and t.get("content"):
                return t["content"].strip()
        return ""
    data = achar_data(s, meta)
    img = meta("og:image", "og:image:url", "twitter:image", "twitter:image:src")
    titulo = meta("og:title", "twitter:title") or (s.title.get_text(" ", strip=True) if s.title else "")
    titulo = re.sub(r"\s*[|\-–]\s*(JOTA|Migalhas|Conjur|Consultor Jur[ií]dico)[^|\-–]*$", "", titulo, flags=re.I).strip()
    resumo = limpar_html(meta("og:description", "description"))
    if cortado(resumo):
        resumo = lide(s) or resumo                     # descrição cortada pelo site: usa o 1º parágrafo da matéria
    return {"titulo": limpar_html(titulo), "data": data, "resumo": cortar(resumo),
            "imagem": urljoin(url, img) if img.startswith(("http", "/")) else ""}

def coletar_rss(sessao, f):
    import feedparser
    r = sessao.get(f["url"], headers=UA, timeout=25)
    r.raise_for_status()
    saida = []
    for e in feedparser.parse(r.content).entries:
        quando = e.get("published_parsed") or e.get("updated_parsed")
        saida.append({
            "url": e.get("link", ""), "titulo": limpar_html(e.get("title", "")),
            "resumo": cortar(limpar_html(e.get("summary", ""))),
            "data": datetime(*quando[:6], tzinfo=timezone.utc) if quando else None,
            "imagem": imagem_do_feed(e),
        })
    return saida

def imagem_do_feed(e):
    """Imagem que alguns feeds já trazem (media:content, media:thumbnail, enclosure). None = ainda não sabemos."""
    for m in (e.get("media_content") or []) + (e.get("media_thumbnail") or []):
        if m.get("url") and (m.get("medium", "image") == "image" or "image" in m.get("type", "image")):
            return m["url"]
    for l in e.get("links", []):
        if l.get("rel") == "enclosure" and "image" in l.get("type", ""):
            return l.get("href")
    return None

def conferir_datas(db, sessao, max_por_vez=60):
    """Matérias cuja data ficou igual à hora da coleta (a página não informava a data nas meta tags):
    abre de novo e procura a data no texto. Corrige as já guardadas com data errada."""
    suspeitas = []
    for u, d, c in db.execute("SELECT url, data, coletado_em FROM itens WHERE categoria != 'video' "
                              "AND (data_conferida IS NULL OR data_conferida = 0) ORDER BY coletado_em DESC"):
        try:
            if abs((datetime.fromisoformat(d) - datetime.fromisoformat(c)).total_seconds()) < 1800:
                suspeitas.append(u)
            else:
                db.execute("UPDATE itens SET data_conferida=1 WHERE url=?", (u,))
        except (TypeError, ValueError):
            suspeitas.append(u)
        if len(suspeitas) >= max_por_vez:
            break
    corrigidas = 0
    for u in suspeitas:
        p = ler_pagina(sessao, u)
        if p and p["data"]:
            db.execute("UPDATE itens SET data=?, data_conferida=1 WHERE url=?", (p["data"].isoformat(), u)); corrigidas += 1
        else:
            db.execute("UPDATE itens SET data_conferida=2 WHERE url=?", (u,))   # 2 = página não informa a data
        time.sleep(1)
    db.commit()
    if suspeitas:
        print(f"Datas: {len(suspeitas)} conferidas, {corrigidas} corrigidas")

def sem_entidades(t):
    """'[&hellip;]' -> '[…]', '&#8220;' -> '“' (o Conjur e alguns blogs mandam o texto com códigos de HTML)."""
    t = html.unescape(html.unescape(t or ""))
    return re.sub(r"\s+", " ", t).strip()


RE_DATA_TITULO = re.compile(r"^\s*(\d{1,2}[./ ]?[a-zç]{3,9}\.?[./ ]?\d{4}|\d{1,2}/\d{1,2}/\d{2,4})\s*[-–—|:]?\s*", re.I)


def arrumar_titulo(t, r=""):
    """Tira a data grudada no começo ('17.dez.2026 Juiz…', '24/11/2026 - Palestra…') e o subtítulo grudado no fim."""
    t = RE_DATA_TITULO.sub("", sem_entidades(t), count=1)
    r = sem_entidades(r)
    if len(r) > 20 and t.endswith(r) and len(t) > len(r) + 10:
        t = t[:-len(r)].strip()
    return t.strip()


def limpar_entidades(db):
    """Conserta o que já está guardado com códigos de HTML e manda conferir de novo os resumos que ficaram cortados."""
    n = 0
    for url, tit, res in db.execute("SELECT url, titulo, resumo FROM itens").fetchall():
        r2 = sem_entidades(res)
        t2 = arrumar_titulo(tit, r2)
        if (t2, r2) != (tit, res):
            db.execute("UPDATE itens SET titulo=?, resumo=?, resumo_conferido=NULL WHERE url=?", (t2, r2, url))
            n += 1
    db.commit()
    if n:
        print(f"Textos: {n} títulos/resumos consertados (códigos de HTML, data ou subtítulo grudados)")


def completar_resumos(db, sessao, max_por_vez=120):
    """Resumos que o site entregou cortados ('…na base de cálculo da'): abre a matéria e usa o 1º parágrafo."""
    limite = (datetime.now(timezone.utc) - timedelta(days=DIAS_NO_SITE)).isoformat()
    lista = [(u, r) for u, r in db.execute("SELECT url, resumo FROM itens WHERE categoria != 'video' AND data >= ? "
                                           "AND (resumo_conferido IS NULL OR resumo_conferido = 0) ORDER BY data DESC", (limite,))]
    feitos = 0
    for u, r in lista:
        if not cortado(r):
            db.execute("UPDATE itens SET resumo_conferido=1 WHERE url=?", (u,)); continue
        if feitos >= max_por_vez:
            break
        p = ler_pagina(sessao, u); feitos += 1
        if p and p["resumo"] and not cortado(p["resumo"]):
            db.execute("UPDATE itens SET resumo=? WHERE url=?", (p["resumo"], u))
        db.execute("UPDATE itens SET resumo_conferido=1 WHERE url=?", (u,))
        time.sleep(1)
    db.commit()
    if feitos:
        print(f"Resumos: {feitos} resumos cortados conferidos")

def completar_imagens(db, sessao, max_por_vez=40):
    """Abre as matérias recentes que ainda não têm imagem e lê a og:image. '' = a página não tem."""
    limite = (datetime.now(timezone.utc) - timedelta(days=DIAS_NO_SITE)).isoformat()
    urls = [u for (u,) in db.execute("SELECT url FROM itens WHERE imagem IS NULL AND categoria != 'video' "
                                     "AND data >= ? ORDER BY data DESC LIMIT ?", (limite, max_por_vez))]
    achadas = 0
    for u in urls:
        _, desc, img = ler_metadados(sessao, u)
        db.execute("UPDATE itens SET imagem=? WHERE url=?", (img or "", u))
        atual = (db.execute("SELECT resumo FROM itens WHERE url=?", (u,)).fetchone() or [""])[0] or ""
        if desc and (not atual or (cortado(atual) and not cortado(desc))):
            db.execute("UPDATE itens SET resumo=? WHERE url=?", (cortar(desc), u))
        achadas += bool(img)
        time.sleep(1)
    db.commit()
    if urls:
        print(f"Imagens: {achadas} de {len(urls)} matérias abertas")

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
            data, desc, img = ler_metadados(sessao, url)
            item["data"] = item["data"] or data
            item["resumo"] = cortar(desc)
            item["imagem"] = img
            time.sleep(1)                   # educação com o site
        saida.append(item)
    return saida

# ------------------------------------------------------------------- banco

def abrir_banco():
    db = sqlite3.connect(BANCO)
    db.execute("""CREATE TABLE IF NOT EXISTS itens(
        url TEXT PRIMARY KEY, fonte TEXT, categoria TEXT, peso INT,
        titulo TEXT, resumo TEXT, data TEXT, coletado_em TEXT)""")
    if "imagem" not in [c[1] for c in db.execute("PRAGMA table_info(itens)")]:
        db.execute("ALTER TABLE itens ADD COLUMN imagem TEXT")     # NULL = ainda não procurada
    if "data_conferida" not in [c[1] for c in db.execute("PRAGMA table_info(itens)")]:
        db.execute("ALTER TABLE itens ADD COLUMN data_conferida INT")   # NULL/0 = data pode ser a hora da coleta
    if "resumo_conferido" not in [c[1] for c in db.execute("PRAGMA table_info(itens)")]:
        db.execute("ALTER TABLE itens ADD COLUMN resumo_conferido INT")
    return db

def guardar(db, fonte, itens):
    for col, tipo in (("imagem", "TEXT"), ("data_conferida", "INT"), ("resumo_conferido", "INT")):
        if col not in [c[1] for c in db.execute("PRAGMA table_info(itens)")]:
            db.execute(f"ALTER TABLE itens ADD COLUMN {col} {tipo}")
    novos = 0
    agora = datetime.now(timezone.utc)
    for it in itens:
        if not it["url"] or not it["titulo"]:
            continue
        it["resumo"] = sem_entidades(it["resumo"])
        it["titulo"] = arrumar_titulo(it["titulo"], it["resumo"])
        if fonte.get("so_secao") and not any(sec in it["url"] for sec in fonte["so_secao"]):
            continue
        if fonte.get("excluir") and re.search(fonte["excluir"], normalizar(it["titulo"] + " " + it["resumo"])):
            continue
        integral = any(sec in it["url"] for sec in fonte.get("secoes_integrais", []))
        if not integral and fonte.get("filtrar", True) and not eh_tributaria(it["titulo"] + " " + it["resumo"]):
            continue
        if it["data"] and it["data"].isoformat() < max(ARQUIVO_DESDE, fonte.get("desde", "")):
            continue                                   # mais antigo que o arquivo do site (ou que o limite da fonte)
        sem_data = it["data"] is None
        data = (it["data"] or agora).isoformat()
        img = None if fonte["categoria"] == "video" else it.get("imagem")
        cat = "analise" if any(sec in it["url"] for sec in fonte.get("secoes_analise", [])) else fonte["categoria"]
        cur = db.execute("INSERT OR IGNORE INTO itens(url,fonte,categoria,peso,titulo,resumo,data,coletado_em,imagem,data_conferida) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (it["url"], fonte["nome"], cat, fonte["peso"],
                          it["titulo"], it["resumo"], data, agora.isoformat(), img, 0 if sem_data else 1))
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
    for f in FONTES:
        if f.get("sitemap_noticias") or f.get("sitemap_mensal") or f.get("historico"):
            try:
                coletar_historico(sessao, db, f, so_testar)
            except Exception as e:
                print(f"FALHA {f['nome']+' (histórico)':<21} {type(e).__name__}: {str(e)[:90]}")
    if not so_testar:
        try:
            processar_fila(sessao, db)
        except Exception as e:
            print(f"FALHA fila {type(e).__name__}: {str(e)[:90]}")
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
    if not so_testar:
        try:
            conferir_datas(db, sessao)
            limpar_entidades(db)
            completar_resumos(db, sessao)
            completar_imagens(db, sessao)
        except Exception as e:
            print(f"FALHA imagens {type(e).__name__}: {str(e)[:90]}")

# ------------------------------------------------------- mapas do site (sitemaps)
NS_SM = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9", "n": "http://www.google.com/schemas/sitemap-news/0.9"}

def ler_sitemap(conteudo):
    """Devolve lista de {url, lastmod, titulo, data} de um sitemap comum ou de notícias."""
    import xml.etree.ElementTree as ET
    raiz = ET.fromstring(conteudo)
    saida = []
    for u in raiz.iterfind("s:url", NS_SM):
        d = {"url": (u.findtext("s:loc", "", NS_SM) or "").strip(), "lastmod": (u.findtext("s:lastmod", "", NS_SM) or "").strip()}
        nw = u.find("n:news", NS_SM)
        if nw is not None:
            d["titulo"] = limpar_html(nw.findtext("n:title", "", NS_SM))
            d["data"] = (nw.findtext("n:publication_date", "", NS_SM) or "").strip()
        saida.append(d)
    return saida

def _quando(txt):
    try:
        d = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        return None

def interessa(f, url, texto=""):
    """A matéria é de uma seção integral, ou de outra seção aceita e com assunto tributário?"""
    if f.get("excluir") and re.search(f["excluir"], normalizar(texto or url.rstrip("/").rsplit("/", 1)[-1].replace("-", " "))):
        return False
    if any(sec in url for sec in f.get("secoes_integrais", [])):
        return True
    if f.get("so_secao") and not any(sec in url for sec in f["so_secao"]):
        return False
    if not f.get("filtrar", True):
        return True
    return eh_tributaria(texto or url.rstrip("/").rsplit("/", 1)[-1].replace("-", " "))

def fonte_da_url(url, padrao=None):
    """Qual fonte (do fontes.py) é dona deste endereço, pelo 'padrao'."""
    for f in FONTES:
        if f.get("padrao") and re.search(f["padrao"], url):
            return f
    return padrao

def _tabelas_historico(db):
    db.execute("CREATE TABLE IF NOT EXISTS fila(url TEXT PRIMARY KEY, fonte TEXT, lastmod TEXT, tentativas INT DEFAULT 0)")
    db.execute("CREATE TABLE IF NOT EXISTS sitemaps_lidos(url TEXT PRIMARY KEY, lido_em TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS historico(fonte TEXT PRIMARY KEY, cursor TEXT, completo INT DEFAULT 0)")

def _estado(db, nome):
    r = db.execute("SELECT cursor, completo FROM historico WHERE fonte=?", (nome,)).fetchone()
    return (r[0], bool(r[1])) if r else (None, False)

def _salvar_estado(db, nome, cursor, completo=False):
    db.execute("INSERT OR REPLACE INTO historico VALUES (?,?,?)", (nome, str(cursor), int(completo)))
    db.commit()

def enfileirar(db, f, url, lastmod="", ja=None):
    if ja is not None and url in ja:
        return 0
    if lastmod and f.get("desde") and lastmod[:10] < f["desde"] and lastmod[:4] > "2004":
        return 0
    return db.execute("INSERT OR IGNORE INTO fila(url,fonte,lastmod) VALUES (?,?,?)", (url, f["nome"], lastmod)).rowcount

def _meses_desde(desde):
    hoje = datetime.now(timezone.utc)
    ano, mes = map(int, desde[:7].split("-"))
    meses = []
    while (ano, mes) <= (hoje.year, hoje.month):
        meses.append((ano, mes)); mes += 1
        if mes > 12: ano, mes = ano + 1, 1
    return meses

NOME_MES = "janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro".split()

def _links(html, base, padrao):
    """(url, texto) dos links de uma página de listagem que casam com o padrão."""
    from bs4 import BeautifulSoup
    vistos, saida = set(), []
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        url = urljoin(base, a["href"]).split("#")[0].split("?")[0]
        tit = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if url not in vistos and re.search(padrao, url) and len(tit) >= 20:
            vistos.add(url); saida.append((url, tit))
    return saida

def coletar_historico(sessao, db, f, so_testar=False):
    """Preenche o arquivo do site desde ARQUIVO_DESDE, aos poucos, sem pesar nos sites.
    O que precisa ser aberto vai para a 'fila' (processar_fila); o que já vem com título entra direto."""
    _tabelas_historico(db)
    ja = {u for (u,) in db.execute("SELECT url FROM itens")}
    nome = f["nome"]
    # mapa de notícias do Google News (JOTA): últimos dias, já com título
    if f.get("sitemap_noticias"):
        r = sessao.get(f["sitemap_noticias"], headers=UA, timeout=25); r.raise_for_status()
        novos = [{"url": d["url"], "titulo": d.get("titulo", ""), "resumo": "", "data": _quando(d.get("data", "")) or _quando(d["lastmod"])}
                 for d in ler_sitemap(r.content) if d["url"] not in ja and interessa(f, d["url"], d.get("titulo", ""))]
        if so_testar:
            print(f"OK   {nome + ' (notícias)':<22} {len(novos):>3} novas no mapa")
        else:
            print(f"{nome + ' (notícias)':<22} {len(novos):>3} no mapa, {guardar(db, f, novos):>3} novas tributárias")
    # mapas mensais (JOTA)
    if f.get("sitemap_mensal"):
        meses = _meses_desde(f.get("historico_desde", ARQUIVO_DESDE))
        recentes, lidos, n = set(meses[-2:]), {u for (u,) in db.execute("SELECT url FROM sitemaps_lidos")}, 0
        for (a, m) in reversed(meses):
            url = f["sitemap_mensal"].format(ano=a, mes=m)
            if (a, m) not in recentes and url in lidos:
                continue
            r = sessao.get(url, headers=UA, timeout=25); r.raise_for_status()
            if so_testar:
                print(f"OK   {nome + f' (mapa {m:02d}/{a})':<22} {len(ler_sitemap(r.content)):>4} endereços"); break
            for d in ler_sitemap(r.content):
                if interessa(f, d["url"]):
                    n += enfileirar(db, f, d["url"], d["lastmod"], ja)
            if (a, m) not in recentes:
                db.execute("INSERT OR REPLACE INTO sitemaps_lidos VALUES (?,?)", (url, datetime.now(timezone.utc).isoformat()))
            time.sleep(1)
        db.commit()
        if not so_testar:
            print(f"{nome + ' (mapas)':<22} {n:>3} novas na fila")
    h = f.get("historico")
    if not h:
        return
    cursor, completo = _estado(db, nome)
    if completo and h["tipo"] != "arquivo_mensal" and not (h["tipo"] == "wp_api" and not (cursor or "").startswith("v2|")):
        return
    n = 0
    if h["tipo"] == "wp_api":
        # API do WordPress: lista de 100 em 100, da mais nova para a mais antiga; já traz título e resumo
        # "v2|": versão que também completa os resumos cortados; quem estava na versão antiga recomeça do início (rápido: 100 por chamada)
        if not (cursor or "").startswith("v2|"):
            cursor, completo = None, False
        antes = cursor[3:] if cursor else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        for _ in range(1 if so_testar else PAGINAS_POR_RODADA):
            r = sessao.get(h["url"], headers=UA, timeout=30, params={"categories": h["categoria"], "after": ARQUIVO_DESDE + "T00:00:00",
                           "before": antes, "per_page": 100, "orderby": "date", "order": "desc", "_fields": "link,title,excerpt,content,date,date_gmt"})
            r.raise_for_status()
            lista = r.json()
            if so_testar:
                print(f"OK   {nome + ' (API)':<22} {len(lista):>3} posts por página"); return
            if not lista:
                completo = True; break
            from bs4 import BeautifulSoup
            itens = []
            for x in lista:
                resumo = limpar_html(x["excerpt"]["rendered"])
                if cortado(resumo) and x.get("content", {}).get("rendered"):
                    resumo = lide(BeautifulSoup(x["content"]["rendered"], "html.parser")) or resumo   # o resumo da Conjur vem cortado: usa o 1º parágrafo
                itens.append({"url": x["link"], "titulo": limpar_html(x["title"]["rendered"]), "resumo": cortar(resumo),
                              "data": _quando(x["date_gmt"] + "+00:00")})
                # já guardada com resumo cortado? troca pelo completo
                db.execute("UPDATE itens SET resumo=? WHERE url=? AND resumo != ?", (cortar(resumo), x["link"], cortar(resumo))) if not cortado(resumo) else None
            n += guardar(db, {**f, "filtrar": False}, itens)     # a categoria já é Tributário
            antes = min(x["date"] for x in lista)
            time.sleep(1)
        _salvar_estado(db, nome, "v2|" + antes, completo)
    elif h["tipo"] == "paginas":
        # páginas de "últimas notícias" numeradas: lê o título no link; só vai para a fila o que for tributário
        pag = int(cursor or h.get("inicio", 2))
        for _ in range(1 if so_testar else PAGINAS_POR_RODADA):
            url = h["url"].format(n=pag)
            r = sessao.get(url, headers=UA, timeout=60); r.raise_for_status()
            links = _links(r.text, url, f["padrao"])
            if so_testar:
                print(f"OK   {nome + ' (páginas)':<22} {len(links):>3} links na página {pag}"); return
            datas = [d for d in (data_pela_url(u) for u, _ in links) if d]
            datas += [datetime(int(a), int(m), int(d), tzinfo=timezone.utc) for d, m, a in re.findall(r"\b(\d{2})/(\d{2})/(20\d{2})\b", r.text)]
            if not links or (datas and max(datas).isoformat() < ARQUIVO_DESDE):
                completo = True; break
            for u, tit in links:
                if interessa(f, u, tit):
                    n += enfileirar(db, f, u, (max(datas).isoformat() if datas else ""), ja)
            pag += 1
            time.sleep(1)
        db.commit()
        _salvar_estado(db, nome, pag, completo)
    elif h["tipo"] == "arquivo_mensal":
        # gov.br: pasta de notícias por mês (…/noticias/2025/janeiro), com páginas de 20 ou 30
        lidos = {u for (u,) in db.execute("SELECT url FROM sitemaps_lidos")}
        meses = _meses_desde(ARQUIVO_DESDE)
        recentes, feitas = set(meses[-2:]), 0
        for (a, m) in reversed(meses):
            base = h["url"].format(ano=a, mes=NOME_MES[m - 1])
            if (a, m) not in recentes and base in lidos:
                continue
            if feitas >= (1 if so_testar else PAGINAS_POR_RODADA):
                break
            ini = 0
            while True:
                url = base + (f"?b_start:int={ini}" if ini else "")
                r = sessao.get(url, headers=UA, timeout=25); r.raise_for_status(); feitas += 1
                pasta = rf"/noticias/{a}/{NOME_MES[m - 1]}/"
                links = [(u, t) for u, t in _links(r.text, url, f.get("padrao", "")) if pasta in u]
                if so_testar:
                    print(f"OK   {nome + f' ({m:02d}/{a})':<22} {len(links):>3} notícias na página"); return
                for u, tit in links:
                    if interessa(f, u, tit):
                        n += enfileirar(db, f, u, f"{a}-{m:02d}-15", ja)
                time.sleep(1)
                if len(links) < h.get("passo", 20) or ini > 600:
                    break
                ini += h.get("passo", 20)
            if (a, m) not in recentes:
                db.execute("INSERT OR REPLACE INTO sitemaps_lidos VALUES (?,?)", (base, datetime.now(timezone.utc).isoformat()))
            db.commit()
    elif h["tipo"] == "sitemap_numerado":
        # Migalhas: sitemap-1.xml é o mais novo; cada endereço vai para a fonte dona do padrão (Migalhas ou Migalhas de Peso)
        k = int(cursor or 1)
        for _ in range(1 if so_testar else 3):
            if k > h.get("max", 60):
                completo = True; break
            url = h["url"].format(n=k)
            r = sessao.get(url, headers=UA, timeout=30); r.raise_for_status()
            entradas = ler_sitemap(r.content)
            if so_testar:
                print(f"OK   {nome + f' (mapa {k})':<22} {len(entradas):>4} endereços"); return
            datas = [d["lastmod"] for d in entradas if d["lastmod"]]
            if not entradas or (datas and max(datas) < ARQUIVO_DESDE):
                completo = True; break
            for d in entradas:
                dono = fonte_da_url(d["url"])
                if dono and dono.get("historico", h) is not None and interessa(dono, d["url"]):
                    if d["lastmod"] and d["lastmod"] < ARQUIVO_DESDE:
                        continue
                    n += enfileirar(db, dono, d["url"], d["lastmod"], ja)
            k += 1
            time.sleep(1)
        db.commit()
        _salvar_estado(db, nome, k, completo)
    print(f"{nome + ' (histórico)':<22} {n:>3} novas" + (" — histórico completo" if completo else ""))

def _num_da_url(u):
    m = re.search(r"/(\d{5,})(?:[/-]|$)", u)
    return int(m.group(1)) if m else None

def processar_fila(sessao, db):
    """Abre as matérias da fila (título, data, resumo, foto), dividindo a cota entre as fontes."""
    _tabelas_historico(db)
    for f in FONTES:
        if f.get("desde"):
            db.execute("DELETE FROM fila WHERE fonte=? AND lastmod != '' AND substr(lastmod,1,4) > '2004' AND substr(lastmod,1,10) < ?",
                       (f["nome"], f["desde"]))
    tamanhos = dict(db.execute("SELECT fonte, COUNT(*) FROM fila GROUP BY fonte").fetchall())
    if not tamanhos:
        return
    total = sum(tamanhos.values())
    nomes = sorted(tamanhos, key=tamanhos.get, reverse=True)
    cotas = {n: max(5, round(FILA_POR_RODADA * tamanhos[n] / total)) for n in nomes}   # fila maior anda mais rápido
    por_nome = {f["nome"]: f for f in FONTES}
    abertas = guardadas = 0
    for nome in nomes:
        f = por_nome.get(nome)
        if not f:
            db.execute("DELETE FROM fila WHERE fonte=?", (nome,)); continue
        for (u,) in db.execute("SELECT url FROM fila WHERE fonte=? ORDER BY lastmod DESC, url DESC LIMIT ?", (nome, cotas[nome])).fetchall():
            p = ler_pagina(sessao, u); abertas += 1
            if p and p["titulo"]:
                if p["data"] and p["data"].isoformat() < max(ARQUIVO_DESDE, f.get("desde", "")):
                    # mais antiga que o arquivo: tira da fila esta e as de número menor (mais antigas) da mesma fonte
                    lim = _num_da_url(u)
                    if lim:
                        velhas = [v for (v,) in db.execute("SELECT url FROM fila WHERE fonte=?", (nome,)) if (_num_da_url(v) or lim + 1) < lim]
                        db.executemany("DELETE FROM fila WHERE url=?", [(v,) for v in velhas])
                else:
                    guardadas += guardar(db, f, [{"url": u, "titulo": p["titulo"], "resumo": p["resumo"], "data": p["data"], "imagem": p["imagem"]}])
                db.execute("DELETE FROM fila WHERE url=?", (u,))
            else:
                db.execute("UPDATE fila SET tentativas = tentativas + 1 WHERE url=?", (u,))
                db.execute("DELETE FROM fila WHERE url=? AND tentativas >= 3", (u,))
            time.sleep(1)
        db.commit()
    resta = dict(db.execute("SELECT fonte, COUNT(*) FROM fila GROUP BY fonte").fetchall())
    print(f"Histórico: {abertas} matérias abertas, {guardadas} guardadas; na fila: " + (", ".join(f"{k} {v}" for k, v in resta.items()) or "nada"))

# --------------------------------------------------------- revistas (OAI-PMH)
NS = {"oai": "http://www.openarchives.org/OAI/2.0/", "dc": "http://purl.org/dc/elements/1.1/",
      "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/"}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
# textos institucionais: ficam no site, mas só aparecem quando a pessoa filtra por eles
SECOES_INSTITUCIONAIS = {"ndir", "cde", "dis", "discursoles", "hom", "np"}   # Nota da Diretoria, Carta dos Editores, Discursos, Homenagem, Nota da Presidência
RE_INSTITUCIONAL = re.compile(r"^(laudatio|discurso\b|abertura\s*-|nota da (presid[eê]ncia|diretoria)|in memoriam|homenagem\b(?! a[o]? )|apresenta[cç][aã]o\s*$|pref[aá]cio\s*$)", re.I)

def eh_institucional(titulo, secao):
    return (secao or "").split(":")[-1].lower() in SECOES_INSTITUCIONAIS or bool(RE_INSTITUCIONAL.search((titulo or "").strip()))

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
        secao = next((e.text.strip() for e in cab.findall("oai:setSpec", NS) if e.text and ":" in e.text), "")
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
            "secao": secao,
        })
    tok = raiz.find(".//oai:resumptionToken", NS)
    token = tok.text.strip() if tok is not None and tok.text and tok.text.strip() else None
    return artigos, apagados, token

def abrir_tabelas_artigos(db):
    db.execute("""CREATE TABLE IF NOT EXISTS artigos(url TEXT PRIMARY KEY, revista TEXT, titulo TEXT,
        autores TEXT, resumo TEXT, palavras TEXT, data TEXT, edicao TEXT, paginas TEXT, colhido_em TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS colheitas(revista TEXT PRIMARY KEY, ultima TEXT)")
    if "secao" not in [c[1] for c in db.execute("PRAGMA table_info(artigos)")]:
        db.execute("ALTER TABLE artigos ADD COLUMN secao TEXT")

def guardar_artigos(db, sigla, artigos, apagados):
    agora = datetime.now(timezone.utc).isoformat()
    for a in artigos:
        db.execute("INSERT OR REPLACE INTO artigos(url,revista,titulo,autores,resumo,palavras,data,edicao,paginas,colhido_em,secao) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (a["url"], sigla, a["titulo"], json.dumps(a["autores"], ensure_ascii=False), a["resumo"],
                    json.dumps(a["palavras"], ensure_ascii=False), a["data"], a["edicao"], a["paginas"], agora, a.get("secao", "")))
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
    cols = ["url", "revista", "titulo", "autores", "resumo", "palavras", "data", "edicao", "paginas", "secao"]
    saida = []
    for linha in db.execute(f"SELECT {','.join(cols)} FROM artigos ORDER BY data DESC, url DESC"):
        a = dict(zip(cols, linha))
        a["autores"] = json.loads(a["autores"] or "[]")
        a["palavras"] = json.loads(a["palavras"] or "[]")
        res = a["resumo"] or ""                      # resumo completo: a página do artigo mostra tudo
        cit = citacoes(a["titulo"] + " " + res + " " + " ".join(a["palavras"]))
        a["chaves"], a["citacoes"] = sorted(cit), sorted(cit.values())
        a["id"] = hashlib.sha1(a["url"].encode()).hexdigest()[:10]
        if eh_institucional(a["titulo"], a.pop("secao")):
            a["institucional"] = True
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
                      "resumo": cortar(limpar_html(desc)),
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
    itens.sort(key=lambda x: datetime.fromisoformat(x["data"]))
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
            if (b["_dt"] - a["_dt"]).days > JANELA_DIAS:
                break                                   # itens em ordem de data: o resto está mais longe ainda
            if a["url"] == b["url"]:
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
    # a mesma matéria guardada duas vezes pela mesma fonte (endereços diferentes): fica só uma
    vistos, unicos = set(), []
    for x in grupo:
        k = (x["fonte"], normalizar(x["titulo"]))
        if k not in vistos:
            vistos.add(k); unicos.append(x)
    grupo[:] = unicos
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
        "resumo": cortar(base["resumo"] or next((x["resumo"] for x in grupo if x["resumo"]), ""), 700),   # corta sem quebrar palavra; o site mostra o começo e o "…" abre o resto
        "editoria": editoria(texto),
        "reforma": bool(RE_REFORMA.search(normalizar(texto))),
        "citacoes": sorted(cit.values()),
        "chaves": sorted(cit.keys()),
        "_cit": cit,
        "data": grupo[0]["data"], "atualizada": grupo[-1]["data"],
        "n_fontes": len({x["fonte"] for x in grupo}),
        "imagem": next(({"src": x["imagem"], "fonte": x["fonte"]} for x in
                        sorted(textos, key=lambda x: (x is not base, -x["peso"])) if x.get("imagem")), None),
        "itens": [{"fonte": x["fonte"], "categoria": x["categoria"], "titulo": x["titulo"],
                   "url": x["url"], "data": x["data"]} for x in grupo],
    }

def montar_dossies(pautas):
    """Pautas que citam a mesma norma/processo viram um dossiê (linha do tempo)."""
    por_chave, rotulo = defaultdict(list), {}
    for p in sorted(pautas, key=lambda p: p["data"]):
        for ch, rot in p["_cit"].items():
            if ch in NORMAS_AMPLAS:
                continue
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

def aplicar_ia(db, itens, pautas, visiveis, dossies, artigos, normas=None):
    ia = IA(db, chamador=chamador_de_teste(), pausa=0 if os.environ.get("IA_EXEMPLOS") else None)
    if not ia.ativa:
        print("IA: desligada (sem GEMINI_API_KEY)")
    resumos = {i["url"]: i["resumo"] for i in itens}
    por_id = {p["id"]: p for p in pautas}
    agora = datetime.now(timezone.utc)
    def ultima(d):
        return max((por_id[i]["atualizada"] for i in d["pautas"] if i in por_id), default="")
    def ativo(d):                                # mesma regra da aba Temas: notícia nos últimos 60 dias e 3 ou mais notícias
        u = ultima(d)
        return len(d["pautas"]) >= 3 and bool(u) and (agora - datetime.fromisoformat(u.replace("Z", "+00:00"))).days <= 60
    def fazer_tema(d):
        ps = sorted((por_id[i] for i in d["pautas"] if i in por_id), key=lambda p: p["data"])
        arts = [a for a in artigos if d["chave"] in a.get("chaves", [])]
        d["n_artigos"] = len(arts)
        txt = ia.texto("tema:" + d["chave"], prompt_tema(d["rotulo"], ps, arts), marca=len(ps))
        if txt:
            d["ficha"] = ler_ficha(txt)
    # 1º resumos das notícias com 2+ fontes que estão no site (o que todo mundo vê), as mais novas primeiro
    candidatas = [p for p in visiveis if len({i["fonte"] for i in p["itens"] if i["categoria"] != "video"}) >= 2]
    for p in sorted(candidatas, key=lambda p: p["atualizada"], reverse=True):
        txt = ia.texto("pauta:" + p["id"], prompt_pauta(p, resumos), lite=True)
        if txt:
            p["resumo_ia"] = txt
    # 2º fichas dos temas ativos (os que aparecem na aba Temas), os mais movimentados primeiro
    temas = sorted(dossies, key=ultima, reverse=True)
    for d in [d for d in temas if ativo(d)]:
        fazer_tema(d)
    # 3º as normas mais citadas
    for n in sorted((normas or {}).values(), key=lambda n: -len(n["pautas"])):
        ps = [por_id[i] for i in n["pautas"] if i in por_id]
        txt = ia.texto("norma:" + n["chave"], prompt_norma(n, ps), marca=len(ps))
        if txt:
            n["ia"] = ler_norma_ia(txt)
    # 4º os temas parados
    for d in [d for d in temas if not ativo(d)]:
        fazer_tema(d)
    if ia.ativa:
        print(f"IA: {ia.feitas} textos novos nesta rodada" + (f", {ia.erros} falhas" if ia.erros else "") + (f", {ia.descartados} descartados pela conferência" if getattr(ia, "descartados", 0) else ""))

def gerar_json(db, saida, dias=DIAS_NO_SITE, amostra=False):
    limite = ARQUIVO_DESDE
    for f in FONTES:                    # colunas de opinião viram "análise" (não disputam a manchete)
        for sec in f.get("secoes_analise", []):
            db.execute("UPDATE itens SET categoria='analise' WHERE fonte=? AND url LIKE ?", (f["nome"], f"%{sec}%"))
    db.commit()
    cols = ["url", "fonte", "categoria", "peso", "titulo", "resumo", "data", "imagem"]
    itens = [dict(zip(cols, r)) for r in db.execute(
        f"SELECT {','.join(cols)} FROM itens WHERE data >= ? ORDER BY data", (limite,))]
    por_nome = {f["nome"]: f for f in FONTES}
    itens = [x for x in itens if x["categoria"] == "video" or x["fonte"] not in por_nome
             or interessa(por_nome[x["fonte"]], x["url"], x["titulo"] + " " + (x["resumo"] or ""))]
    repetidas = Counter(x["imagem"] for x in itens if x["imagem"])
    for x in itens:                     # logotipo/imagem genérica do site aparece em muitas matérias
        if x["imagem"] and repetidas[x["imagem"]] >= 3:
            x["imagem"] = ""
    pautas = [montar_pauta(g) for g in agrupar(itens)]
    pautas.sort(key=lambda p: (p["atualizada"], p["n_fontes"]), reverse=True)
    dossies = montar_dossies(pautas)
    corte = (datetime.now(timezone.utc) - timedelta(days=dias)).isoformat()
    visiveis = [p for p in pautas if p["atualizada"] >= corte]
    artigos = gerar_artigos(db)
    normas = montar_normas(db, pautas)
    aplicar_ia(db, itens, pautas, visiveis, dossies, artigos, normas)
    for p in pautas:
        p.pop("_cit", None)
        if p["atualizada"] < corte:
            p["resumo"] = cortar(p["resumo"], 320)      # notícias antigas: resumo curto, para o arquivo carregar rápido
    ids_tema = {i for d in dossies for i in d["pautas"]}
    arquivo = [p for p in pautas if p["atualizada"] < corte and p["id"] not in ids_tema]   # resto do arquivo: carregado só na busca
    dados = {"gerado_em": datetime.now(timezone.utc).isoformat(), "amostra": amostra,
             "fontes": sorted({f["nome"] for f in FONTES}),
             "pautas": visiveis,
             "historico": [p for p in pautas if p["atualizada"] < corte and p["id"] in ids_tema],   # linhas do tempo dos temas
             "dossies": dossies,
             "normas": normas}
    Path(saida).parent.mkdir(parents=True, exist_ok=True)
    Path(saida).write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    Path(saida).with_name("artigos.json").write_text(json.dumps(artigos, ensure_ascii=False), encoding="utf-8")
    Path(saida).with_name("historico.json").write_text(json.dumps(arquivo, ensure_ascii=False), encoding="utf-8")
    print(f"{len(artigos)} artigos -> {Path(saida).with_name('artigos.json')}")
    modelo = BASE / "site" / "modelo.html"
    if modelo.exists():                       # página estática pronta, com os dados dentro
        embutido = json.dumps(dados, ensure_ascii=False).replace("</", "<\\/")
        emb_art = json.dumps(artigos, ensure_ascii=False).replace("</", "<\\/")
        pagina = Path(saida).with_name("index.html")
        emb_hist = json.dumps(arquivo, ensure_ascii=False).replace("</", "<\\/")
        pagina.write_text(modelo.read_text(encoding="utf-8").replace("__DADOS__", embutido).replace("__ARTIGOS__", emb_art)
                          .replace("__HISTORICO__", emb_hist), encoding="utf-8")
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
