"""Confere o agrupamento com 20 matérias reais (29/11 a 10/12/2026). Rode: python teste/teste_agrupamento.py"""
import json, subprocess, sys
from pathlib import Path

aqui = Path(__file__).resolve().parent
raiz = aqui.parent
(raiz / "noticias.db").unlink(missing_ok=True)
import os
amb = {**os.environ, "IA_EXEMPLOS": str(aqui / "ia_exemplos.json")}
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
arts = json.loads((aqui / "artigos.json").read_text(encoding="utf-8"))
confere(len(arts) == 18 and {a["revista"] for a in arts} == {"RDTA", "RDTI-Atual"}, "Artigos: 18 artigos das duas revistas do IBDT")
confere(any("resp 1864227" in a["chaves"] for a in arts), "Artigos: citação de REsp reconhecida para ligar a dossiês")
import sys as _s; _s.path.insert(0, str(raiz)); import agregador as A
arts_x, apag, tok = A.ler_oai((aqui / "oai_exemplo.xml").read_bytes(), "https://x/article/view/")
confere(len(arts_x) == 1 and arts_x[0]["titulo"].startswith("A Nova Técnica") and apag and tok == "tok123",
        "OAI: título em português, editorial ignorado, registro apagado e paginação reconhecidos")
print("\n" + ("Tudo certo." if not erros else f"{len(erros)} problema(s)."))
sys.exit(1 if erros else 0)
