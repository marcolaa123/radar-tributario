"""Confere o agrupamento com 20 matérias reais (29/11 a 10/12/2026). Rode: python teste/teste_agrupamento.py"""
import json, subprocess, sys
from pathlib import Path

aqui = Path(__file__).resolve().parent
raiz = aqui.parent
(raiz / "noticias.db").unlink(missing_ok=True)
import os
amb = {**os.environ, "IA_EXEMPLOS": str(aqui / "ia_exemplos.json"), "NORMAS_OFFLINE": "1"}
subprocess.run([sys.executable, str(raiz / "agregador.py"), "--importar", str(aqui / "amostra.json"),
                "--importar-artigos", str(aqui / "amostra_artigos.json"),
                "--saida", str(aqui / "saida.json")], check=True, env=amb)
d = json.loads((aqui / "saida.json").read_text(encoding="utf-8"))
pautas = d["pautas"] + d["historico"]

def pauta_de(trecho_url):
    return next(p for p in pautas if any(trecho_url in i["url"] for i in p["itens"]))

erros = []
def confere(cond, msg):
    print(("ok   " if cond else "ERRO ") + msg)
    if not cond:
        erros.append(msg)

p = pauta_de("fazenda-e-cgibs")
confere(p["n_fontes"] == 7, "Decreto 13.194: Fazenda, Receita, Jornal Contábil, CRC-MA, Contábeis, BMA e o vídeo do IBET numa pauta só")
confere(p["titulo"].startswith("Fazenda e CGIBS"), "Decreto 13.194: título vem da notícia, não do vídeo")
confere(pauta_de("@agorafiscal")["tipo"] == "video", "Vídeo sem notícia correspondente vira pauta só de vídeo")
confere(p["editoria"] == "Normas e Fisco" and p["reforma"], "Decreto 13.194: editoria Normas e Fisco, marcada como reforma")
confere(pauta_de("agenciabrasil")["id"] == pauta_de("senado.leg.br")["id"], "CBS 10,5%: Senado e Agência Brasil juntos mesmo com títulos diferentes")
confere(pauta_de("jota.info/tributos")["id"] != pauta_de("depeso/470238")["id"], "Devedor contumaz: fala da PGFN e artigo sobre a ADI 7.943 ficam separados")
confere(pauta_de("pautas-bomba")["editoria"] == "STF", "Pautas-bomba: editoria STF")
confere(pauta_de("depeso/469080")["tipo"] == "artigo", "Tema 1.348: artigo de opinião não vira notícia")
dos = {x["rotulo"].split("/")[0]: x for x in d["dossies"]}
confere("MP 1.399" in dos and len(dos["MP 1.399"]["pautas"]) == 3, "Dossiê MP 1.399 liga 3 pautas (nov a dez)")
confere("LC 225" in dos, "Dossiê LC 225 (devedor contumaz) liga a regulamentação de março às notícias de dezembro")
confere(p.get("resumo_ia", "").startswith("O Ministério da Fazenda"), "IA: pauta com várias fontes ganha resumo")
fichas = {x["rotulo"]: x.get("ficha", {}) for x in d["dossies"]}
confere(fichas.get("LC 225/2026", {}).get("nome") == "Devedor contumaz", "IA: tema ganha ficha com nome em linguagem simples")
nm = d.get("normas", {})
confere(nm.get("decreto 13194", {}).get("nome") == "Decreto nº 13.194/2026" and "planalto.gov.br" in (nm["decreto 13194"].get("link") or ""),
        "Normas: nome por extenso e link do Planalto")
confere(all(x["chave"] not in ("lc 214", "ec 132") for x in d["dossies"]), "Temas: leis amplas (LC 214, EC 132) não viram tema")
arts = json.loads((aqui / "artigos.json").read_text(encoding="utf-8"))
confere(len(arts) == 18 and {a["revista"] for a in arts} == {"RDTA", "RDTI-Atual"}, "Artigos: 18 artigos das duas revistas do IBDT")
confere(any("resp 1864227" in a["chaves"] for a in arts), "Artigos: citação de REsp reconhecida para ligar a dossiês")
import sys as _s; _s.path.insert(0, str(raiz)); import agregador as A
arts_x, apag, tok = A.ler_oai((aqui / "oai_exemplo.xml").read_bytes(), "https://x/article/view/")
confere(len(arts_x) == 1 and arts_x[0]["titulo"].startswith("A Nova Técnica") and apag and tok == "tok123",
        "OAI: título em português, editorial ignorado, registro apagado e paginação reconhecidos")
# ---- imagens: og:image da matéria e descarte da imagem padrão do site
import agregador as _ag
class _R:  # resposta falsa
    status_code = 200
    text = '<html><head><meta property="og:image" content="/fotos/stf.jpg"><meta property="og:description" content="x"></head></html>'
class _S:
    def get(self, *a, **k): return _R()
_, _, _img = _ag.ler_metadados(_S(), "https://www.conjur.com.br/2026-dez-14/materia/")
assert _img == "https://www.conjur.com.br/fotos/stf.jpg", _img
print("ok Imagens: og:image lida da matéria")

# ---- JOTA: mapa de notícias, mapa mensal (histórico), fila e colunas como análise
import sqlite3 as _sq
_NEWS = b"""<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
<url><loc>https://www.jota.info/stf/do-supremo/stf-confirma-decisao-contra-sicobe-no-icms</loc><news:news><news:publication_date>2026-12-09T10:00:00-03:00</news:publication_date><news:title>STF decide sobre ICMS no setor de bebidas</news:title></news:news></url>
<url><loc>https://www.jota.info/executivo/fazenda-propoe-mecanismos-contra-fraudes-no-carbono</loc><news:news><news:publication_date>2026-12-08T10:00:00-03:00</news:publication_date><news:title>Mercado de carbono ganha regra</news:title></news:news></url>
</urlset>"""
_MES = b"""<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.jota.info/tributos/carf-afasta-funrural-de-exportadora</loc><lastmod>2025-01-10T10:00:00-03:00</lastmod></url>
<url><loc>https://www.jota.info/opiniao-e-analise/artigos/reforma-tributaria-menos-pressa</loc><lastmod>2025-01-11T10:00:00-03:00</lastmod></url>
<url><loc>https://www.jota.info/opiniao-e-analise/artigos/saude-digital-no-sus</loc><lastmod>2025-01-12T10:00:00-03:00</lastmod></url>
</urlset>"""
class _RR:
    def __init__(s, c, t=""): s.content, s.text, s.status_code = c, t, 200
    def raise_for_status(s): pass
    def json(s): return __import__("json").loads(s.content)
class _SS:
    def get(s, url, **k):
        if "google-news" in url: return _RR(_NEWS)
        if "sitemap-post" in url: return _RR(_MES if "-1-2025" in url else b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>')
        slug = url.rsplit("/", 1)[-1]
        return _RR(b"", f'<html><head><meta property="og:title" content="{slug.replace("-", " ").title()} - JOTA"><meta property="article:published_time" content="2025-01-10T10:00:00-03:00"><meta property="og:description" content="Texto sobre tributos."></head></html>')
_ag.time.sleep = lambda *_: None
_db = _sq.connect(":memory:"); _db.execute("CREATE TABLE itens(url TEXT PRIMARY KEY, fonte TEXT, categoria TEXT, peso INT, titulo TEXT, resumo TEXT, data TEXT, coletado_em TEXT, imagem TEXT)")
_f = next(x for x in _ag.FONTES if x["nome"] == "JOTA")
_ag.coletar_historico(_SS(), _db, _f); _ag.processar_fila(_SS(), _db)
_urls = {u: c for u, c in _db.execute("SELECT url, categoria FROM itens")}
assert "https://www.jota.info/stf/do-supremo/stf-confirma-decisao-contra-sicobe-no-icms" in _urls, _urls      # outra seção, com palavra tributária
assert not any("carbono" in u for u in _urls), _urls                                                        # seção fora da lista
assert _urls.get("https://www.jota.info/tributos/carf-afasta-funrural-de-exportadora") == "imprensa", _urls  # histórico de janeiro/2025
assert _urls.get("https://www.jota.info/opiniao-e-analise/artigos/reforma-tributaria-menos-pressa") == "analise", _urls
assert not any("saude-digital" in u for u in _urls), _urls                                                  # coluna sem assunto tributário
_t = _db.execute("SELECT titulo FROM itens WHERE url LIKE '%funrural%'").fetchone()[0]
assert _t == "Carf Afasta Funrural De Exportadora", _t                                                      # sem o " - JOTA"
_lidos = _db.execute("SELECT COUNT(*) FROM sitemaps_lidos").fetchone()[0]
assert _lidos >= 20, _lidos                                                                                 # meses antigos não são relidos
print("ok JOTA: mapa de notícias, histórico desde 2025, fila e colunas como análise")

# ---- histórico das outras fontes (respostas falsas): Conjur (API), Câmara (páginas), Fazenda (arquivo mensal), Migalhas (mapas)
import json as _js
class _H:
    def get(self, url, params=None, **k):
        if "wp-json" in url:
            antes = (params or {}).get("before", "")
            if antes > "2024-03-01T10:00:00":
                return _RR(_js.dumps([{"link": "https://conjur.com.br/2024-mar-01/stj-decide-icms/", "title": {"rendered": "STJ decide ICMS"},
                    "excerpt": {"rendered": "<p>Resumo</p>"}, "date": "2024-03-01T10:00:00", "date_gmt": "2024-03-01T13:00:00"}]).encode())
            return _RR(b"[]")
        if "camara.leg.br/noticias/ultimas" in url:
            n = int(url.rsplit("=", 1)[-1])
            if n == 2:
                return _RR(b"", '<a href="/noticias/1280938-comissao-aprova-isencao-de-iptu-para-idosos">Comissao aprova isencao de IPTU para idosos</a> 16/06/2024 '
                                 '<a href="/noticias/1280937-comissao-debate-esporte-feminino-no-pais">Comissao debate esporte feminino no pais</a>')
            return _RR(b"", '<a href="/noticias/900-velha-noticia-sobre-icms-e-tal">Velha noticia sobre ICMS e tal coisa</a> 10/10/2022')
        if "fazenda/pt-br/assuntos/noticias/" in url and "b_start" not in url and url.count("/") == 8:
            ano, mes = url.rstrip("/").split("/")[-2:]
            if (ano, mes) == ("2023", "janeiro"):
                return _RR(b"", f'<a href="https://www.gov.br/fazenda/pt-br/assuntos/noticias/2023/janeiro/pgfn-lanca-transacao-tributaria-nova">PGFN lança transação tributária nova</a>'
                                 f'<a href="https://www.gov.br/fazenda/pt-br/assuntos/noticias/2023/janeiro/ministro-visita-feira-de-livros">Ministro visita feira de livros na capital</a>')
            return _RR(b"", "")
        if "migalhas.com.br/sitemap-" in url:
            k = int(re.search(r"sitemap-(\d+)", url).group(1))
            if k == 1:
                return _RR(b"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.migalhas.com.br/quentes/470000/stj-julga-tese-sobre-pis-e-cofins</loc><lastmod>2026-11-01</lastmod></url>
<url><loc>https://www.migalhas.com.br/depeso/469000/reflexoes-sobre-o-itcmd-na-heranca</loc><lastmod>2026-10-01</lastmod></url>
<url><loc>https://www.migalhas.com.br/quentes/468000/tribunal-julga-caso-de-familia</loc><lastmod>2026-10-01</lastmod></url></urlset>""")
            return _RR(b"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://www.migalhas.com.br/quentes/100/x-icms</loc><lastmod>2010-01-01</lastmod></url></urlset>""")
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        data = "2022-05-01T10:00:00-03:00" if "velha" in slug else ("2025-03-01T10:00:00-03:00" if "depeso" in url else "2024-06-16T10:00:00-03:00")
        return _RR(b"", f'<html><head><meta property="og:title" content="{slug.replace("-", " ")}"><meta property="article:published_time" content="{data}"></head></html>')
import re
_ag.PAGINAS_POR_RODADA = 3
_db2 = _sq.connect(":memory:"); _db2.execute("CREATE TABLE itens(url TEXT PRIMARY KEY, fonte TEXT, categoria TEXT, peso INT, titulo TEXT, resumo TEXT, data TEXT, coletado_em TEXT, imagem TEXT)")
_mes_atual = _ag._meses_desde(_ag.ARQUIVO_DESDE)
for _nome in ("Conjur", "Agência Câmara", "Ministério da Fazenda", "Migalhas"):
    _f = next(x for x in _ag.FONTES if x["nome"] == _nome)
    for _ in range(50):                        # várias rodadas até completar
        _ag.coletar_historico(_H(), _db2, _f)
_ag.FILA_POR_RODADA = 50
_ag.processar_fila(_H(), _db2)
_u = {u: (f, c, d) for u, f, c, d in _db2.execute("SELECT url, fonte, categoria, data FROM itens")}
assert "https://conjur.com.br/2024-mar-01/stj-decide-icms/" in _u, _u
assert any("isencao-de-iptu" in u for u in _u) and not any("esporte-feminino" in u for u in _u), _u
assert not any("velha-noticia" in u for u in _u), _u                                        # anterior a 2023: fica de fora
assert any("transacao-tributaria" in u for u in _u) and not any("feira-de-livros" in u for u in _u), _u
assert _u.get("https://www.migalhas.com.br/quentes/470000/stj-julga-tese-sobre-pis-e-cofins", ("",))[0] == "Migalhas", _u
assert _u.get("https://www.migalhas.com.br/depeso/469000/reflexoes-sobre-o-itcmd-na-heranca", ("", ""))[:2] == ("Migalhas de Peso", "analise"), _u
assert not any("caso-de-familia" in u for u in _u), _u
assert all(d >= "2023" for _, _, d in _u.values()), _u
_comp = dict(_db2.execute("SELECT fonte, completo FROM historico"))
assert _comp.get("Conjur") == 1 and _comp.get("Agência Câmara") == 1 and _comp.get("Migalhas") == 1, _comp
print("ok Histórico: Conjur (API), Câmara (páginas), Fazenda (arquivo mensal), Migalhas (mapas); só tributário e desde 2023")

# ---- datas: página sem meta tag de data -> data lida no texto; datas erradas já guardadas são corrigidas
class _D:
    def get(self, url, **k):
        return _RR(b"", '<html><body><header>Terça, 15/12/2026</header><article><h1>Comissão debate reforma</h1>'
                         '<p>08/12/2026 - 07:40</p><p>Texto da matéria.</p></article></body></html>')
_db3 = _sq.connect(":memory:"); _ag.abrir_banco.__globals__  # só para usar a mesma estrutura
_db3.execute("CREATE TABLE itens(url TEXT PRIMARY KEY, fonte TEXT, categoria TEXT, peso INT, titulo TEXT, resumo TEXT, data TEXT, coletado_em TEXT, imagem TEXT, data_conferida INT)")
_db3.execute("INSERT INTO itens VALUES ('https://www.camara.leg.br/noticias/1-comissao','Agência Câmara','oficial',3,'Comissão debate','', '2026-12-15T16:00:00+00:00','2026-12-15T16:00:05+00:00','',NULL)")
_ag.conferir_datas(_db3, _D())
_d = _db3.execute("SELECT data FROM itens").fetchone()[0]
assert _d.startswith("2026-12-08T07:40"), _d
print("ok Datas: lida no texto da página e data errada já guardada corrigida")

print("\n" + ("Tudo certo." if not erros else f"{len(erros)} problema(s)."))
sys.exit(1 if erros else 0)
