"""
Resumos de IA com o Gemini (nível gratuito da API).

- Só roda se existir a variável GEMINI_API_KEY (o segredo do GitHub).
- Guarda cada resumo no banco: se as matérias de uma pauta não mudaram, reaproveita o texto
  e não chama a IA de novo.
- Faz no máximo IA_MAX chamadas por rodada e espera IA_PAUSA segundos entre elas,
  para ficar dentro dos limites do nível gratuito.
- A IA só recebe título e trecho das matérias (o que já é público) e é instruída a não inventar.

Para trocar de modelo: variável GEMINI_MODEL (padrão gemini-2.5-flash).
"""
import hashlib, os, re, time
from datetime import datetime, timezone

MODELO = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
URL = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
MAX_POR_RODADA = int(os.environ.get("IA_MAX", "30"))
PAUSA = float(os.environ.get("IA_PAUSA", "7"))

REGRAS = ("Use APENAS as informações fornecidas abaixo. Não invente números, datas, nomes, "
          "votos ou conclusões que não estejam no texto. Escreva em português do Brasil, "
          "em tom jornalístico e neutro, sem opinião, sem marcadores, sem negrito e sem títulos. "
          "Na primeira vez que citar uma sigla, escreva o nome por extenso seguido da sigla entre parênteses, "
          "ex.: 'Lei Complementar (LC) nº 239/2026', 'Imposto de Renda da Pessoa Jurídica (IRPJ)'. "
          "Escreva para quem tem pouco conhecimento do assunto: explique o efeito prático em palavras simples.")


class IA:
    def __init__(self, db, chamador=None, pausa=None):
        self.db = db
        self.chave = os.environ.get("GEMINI_API_KEY", "").strip()
        self.chamador = chamador
        self.pausa = PAUSA if pausa is None else pausa
        self.feitas = self.erros = 0
        db.execute("CREATE TABLE IF NOT EXISTS ia(chave TEXT PRIMARY KEY, assinatura TEXT, texto TEXT, gerado_em TEXT)")

    @property
    def ativa(self):
        return bool(self.chave) or self.chamador is not None

    def _gemini(self, prompt):
        import requests
        r = requests.post(URL.format(m=MODELO), timeout=90,
                          headers={"x-goog-api-key": self.chave, "Content-Type": "application/json"},
                          json={"contents": [{"parts": [{"text": prompt}]}],
                                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 600}})
        if r.status_code == 429:
            raise RuntimeError("limite do nível gratuito atingido (429)")
        r.raise_for_status()
        partes = r.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in partes)

    def texto(self, chave, prompt):
        assinatura = hashlib.sha1(prompt.encode()).hexdigest()
        linha = self.db.execute("SELECT assinatura, texto FROM ia WHERE chave=?", (chave,)).fetchone()
        if linha and linha[0] == assinatura:
            return linha[1]
        antigo = linha[1] if linha else None
        if not self.ativa or self.feitas >= MAX_POR_RODADA or self.erros >= 3:
            return antigo                       # sem cota nesta rodada: mantém o texto anterior
        try:
            bruto = (self.chamador or self._gemini)(prompt)
        except Exception as e:
            self.erros += 1
            print(f"IA: falhou em {chave}: {type(e).__name__}: {str(e)[:120]}")
            return antigo
        txt = re.sub(r"\*\*?|^#+\s*", "", (bruto or "").strip(), flags=re.M).strip()
        if not txt:
            return antigo
        self.feitas += 1
        self.db.execute("INSERT OR REPLACE INTO ia VALUES (?,?,?,?)",
                        (chave, assinatura, txt, datetime.now(timezone.utc).isoformat()))
        self.db.commit()
        if self.pausa:
            time.sleep(self.pausa)
        return txt


def _linhas(itens, limite=12):
    out = []
    for i in itens[:limite]:
        trecho = (i.get("resumo") or "")[:400]
        out.append(f"- [{i['fonte']}, {i['data'][:10]}] {i['titulo']}" + (f" — {trecho}" if trecho else ""))
    return "\n".join(out)


def prompt_pauta(p, resumos_por_url):
    itens = [{**i, "resumo": resumos_por_url.get(i["url"], "")} for i in p["itens"] if i["categoria"] != "video"]
    return (f"Várias fontes publicaram matérias sobre o mesmo fato de Direito Tributário. {REGRAS}\n"
            f"Escreva um resumo de 2 a 3 frases (até 70 palavras) explicando o fato. "
            f"Se as fontes divergirem em algum ponto, diga isso.\n\nMatérias:\n{_linhas(itens)}")


def prompt_tema(rotulo, pautas, artigos):
    linhas = _linhas([{"fonte": ", ".join(sorted({i["fonte"] for i in p["itens"]}))[:60], "data": p["data"],
                       "titulo": p["titulo"], "resumo": p.get("resumo", "")} for p in pautas], 10)
    doutr = "\n".join(f"- {a['titulo']} ({a['revista']}, {a['edicao']})" for a in artigos[:5])
    return (f"Você escreve a ficha de um tema acompanhado por um portal de notícias tributárias. "
            f"O tema reúne tudo o que cita: {rotulo}. {REGRAS}\n"
            f"Responda exatamente em 4 linhas, cada uma começando com o rótulo indicado:\n"
            f"Nome: (de 2 a 6 palavras, o assunto em linguagem simples, ex.: 'Devedor contumaz')\n"
            f"O que é: (2 a 3 frases: o que a norma ou o fato faz e qual o efeito prático para quem é atingido)\n"
            f"Onde está a discussão: (1 a 2 frases)\nMais recente: (1 frase, com a data)\n"
            f"Total de até 160 palavras.\n\nNotícias do tema, da mais antiga para a mais recente:\n{linhas}"
            + (f"\n\nArtigos de revista que tratam do tema:\n{doutr}" if doutr else ""))


def ler_ficha(txt):
    """Transforma as 4 linhas da ficha do tema em campos. Tolera variações pequenas."""
    campos = {}
    for chave, rot in (("nome", r"nome"), ("o_que_e", r"o que [eé]"), ("discussao", r"onde est[aá] a discuss[aã]o"),
                       ("recente", r"mais recente")):
        m = re.search(rf"^\s*{rot}\s*:\s*(.+)$", txt or "", re.I | re.M)
        if m:
            campos[chave] = m.group(1).strip().strip("'\"")
    return campos
