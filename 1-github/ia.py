"""
Resumos de IA com o Gemini (nível gratuito da API).

- Só roda se existir a variável GEMINI_API_KEY (o segredo do GitHub).
- Guarda cada resumo no banco: se as matérias de uma pauta não mudaram, reaproveita o texto
  e não chama a IA de novo.
- Faz no máximo IA_MAX chamadas por rodada e espera IA_PAUSA segundos entre elas,
  para ficar dentro dos limites do nível gratuito.
- A IA só recebe título e trecho das matérias (o que já é público) e é instruída a não inventar.

Modelo: escolhido sozinho na lista de modelos da sua chave (o "Flash" mais novo que gera texto).
O Google aposenta modelos de tempos em tempos; assim o robô não quebra quando isso acontece.
Para forçar um modelo: variável GEMINI_MODEL (ex.: gemini-3.5-flash).
"""
import hashlib, os, re, time
from datetime import datetime, timezone

MODELO_FIXO = os.environ.get("GEMINI_MODEL", "").strip()
LISTA = "https://generativelanguage.googleapis.com/v1beta/models"
URL = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
MAX_POR_RODADA = int(os.environ.get("IA_MAX", "30"))
PAUSA = float(os.environ.get("IA_PAUSA", "7"))

REGRAS = ("Use APENAS as informações fornecidas abaixo. Não invente números, datas, nomes, "
          "votos ou conclusões que não estejam no texto. Escreva em português do Brasil, "
          "em tom jornalístico e neutro, sem opinião, sem marcadores, sem negrito e sem títulos. "
          "Na primeira vez que citar uma sigla, escreva o nome por extenso seguido da sigla entre parênteses, "
          "ex.: 'Lei Complementar (LC) nº 239/2026', 'Imposto de Renda da Pessoa Jurídica (IRPJ)'. "
          "Escreva para quem tem pouco conhecimento do assunto: explique o efeito prático em palavras simples.")


def _numeros(t):
    """Números com 2+ dígitos de um texto (1.234 e 1234 contam igual)."""
    return {re.sub(r"\D", "", n).lstrip("0") for n in re.findall(r"\d[\d.,]*\d", t)} - {""}


def conferir(texto, prompt):
    """Recusa o texto se ele trouxer algum número (lei, valor, data, %) que não está nas matérias enviadas."""
    fonte = _numeros(prompt)
    soltos = [n for n in _numeros(texto) if n not in fonte and not any(n in f for f in fonte)]
    return soltos


class IA:
    def __init__(self, db, chamador=None, pausa=None):
        self.db = db
        self.chave = os.environ.get("GEMINI_API_KEY", "").strip()
        self.chamador = chamador
        self.pausa = PAUSA if pausa is None else pausa
        self.feitas = self.erros = 0
        db.execute("CREATE TABLE IF NOT EXISTS ia(chave TEXT PRIMARY KEY, assinatura TEXT, texto TEXT, gerado_em TEXT)")
        if "marca" not in [c[1] for c in db.execute("PRAGMA table_info(ia)")]:
            db.execute("ALTER TABLE ia ADD COLUMN marca INT")
        self.esgotados = set()                  # modelos que bateram no limite do dia nesta rodada
        self.sem_cota = False

    @property
    def ativa(self):
        return bool(self.chave) or self.chamador is not None

    def _modelos(self):
        """Modelos de texto 'Flash' disponíveis para a chave, do melhor para o pior."""
        import requests
        nomes, token = [], ""
        for _ in range(5):
            r = requests.get(LISTA, timeout=30, headers={"x-goog-api-key": self.chave},
                             params={"pageSize": 1000, **({"pageToken": token} if token else {})})
            r.raise_for_status()
            j = r.json()
            nomes += [m["name"].split("/")[-1] for m in j.get("models", [])
                      if "generateContent" in m.get("supportedGenerationMethods", [])]
            token = j.get("nextPageToken")
            if not token:
                break
        ruins = re.compile(r"tts|image|live|audio|embed|vision|robotics|computer|thinking|exp|learnlm|gemma|-\d{2}-\d{2}|\d{3}$")
        def nota(n):
            v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
            return (0 if "preview" in n else 1, 0 if "lite" in n else 1, float(v.group(1)) if v else 0, "latest" not in n)
        def versao(n):
            v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
            return float(v.group(1)) if v else 0
        bons = [n for n in nomes if "flash" in n and not ruins.search(n) and versao(n) >= 2.5]   # nada de modelo antigo
        return sorted(set(bons), key=nota, reverse=True)

    def _modelo(self, trocar=False):
        if MODELO_FIXO and not trocar:
            return MODELO_FIXO
        if trocar or not getattr(self, "_escolhidos", None):
            self._escolhidos = [m for m in self._modelos() if m != getattr(self, "_atual", None)]
            if not self._escolhidos:
                raise RuntimeError("nenhum modelo Flash disponível para esta chave")
            self._atual = self._escolhidos[0]
            print(f"IA: usando o modelo {self._atual}")
        return self._atual

    def _proximo_modelo(self):
        """Passa para o próximo modelo da lista que ainda tem cota (cada modelo tem a sua cota grátis)."""
        if not getattr(self, "_escolhidos", None):
            self._escolhidos = self._modelos()
        livres = [m for m in self._escolhidos if m not in self.esgotados]
        if not livres:
            return None
        self._atual = livres[0]
        print(f"IA: usando o modelo {self._atual}")
        return self._atual

    def _gemini(self, prompt):
        import requests
        modelo = self._modelo()
        for _ in range(6):
            r = requests.post(URL.format(m=modelo), timeout=120,
                              headers={"x-goog-api-key": self.chave, "Content-Type": "application/json"},
                              json={"contents": [{"parts": [{"text": prompt}]}],
                                    "generationConfig": {"temperature": 0.2, "maxOutputTokens": 4096}})
            if r.status_code in (404, 429):     # aposentado ou sem cota hoje: tenta o próximo modelo
                self.esgotados.add(modelo)
                if r.status_code == 429:
                    print(f"IA: {modelo} chegou ao limite grátis de hoje")
                modelo = None if MODELO_FIXO else self._proximo_modelo()
                if not modelo:
                    self.sem_cota = True
                    raise RuntimeError("todos os modelos chegaram ao limite grátis (429)")
                if "lite" in modelo and not getattr(self, "_permitir_lite", True):
                    raise RuntimeError("só o modelo Lite tem cota agora; este texto fica para a próxima rodada")
                continue
            break
        r.raise_for_status()
        partes = r.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in partes)

    def texto(self, chave, prompt, marca=None, lite=False):
        """marca = quantas notícias o assunto tem; o texto só é refeito com 3 notícias novas ou após 7 dias."""
        assinatura = hashlib.sha1(prompt.encode()).hexdigest()
        linha = self.db.execute("SELECT assinatura, texto, gerado_em, marca FROM ia WHERE chave=?", (chave,)).fetchone()
        if linha and linha[0] == assinatura:
            return linha[1]
        antigo = linha[1] if linha else None
        if linha and marca is not None and linha[3] is not None and marca - linha[3] < 3:
            idade = datetime.now(timezone.utc) - datetime.fromisoformat(linha[2])
            if idade.days < 7:
                return antigo                   # pouca novidade: guarda a cota para o que ainda não tem texto
        if not self.ativa or self.feitas >= MAX_POR_RODADA or self.erros >= 3 or self.sem_cota:
            return antigo                       # sem cota nesta rodada: mantém o texto anterior
        if not lite and "lite" in (getattr(self, "_atual", "") or ""):
            return antigo                       # fichas de tema e norma só com o modelo principal; espera a cota do dia seguinte
        self._permitir_lite = lite
        try:
            bruto = (self.chamador or self._gemini)(prompt)
        except Exception as e:
            self.erros += 1
            print(f"IA: falhou em {chave}: {type(e).__name__}: {str(e)[:120]}")
            return antigo
        txt = re.sub(r"\*\*?|^#+\s*", "", (bruto or "").strip(), flags=re.M).strip()
        if not txt:
            return antigo
        soltos = conferir(txt, prompt)
        if soltos:
            self.descartados = getattr(self, "descartados", 0) + 1
            print(f"IA: descartei o texto de {chave}: traz número que não está nas matérias ({', '.join(soltos[:3])})")
            return antigo
        self.feitas += 1
        self.db.execute("INSERT OR REPLACE INTO ia(chave, assinatura, texto, gerado_em, marca) VALUES (?,?,?,?,?)",
                        (chave, assinatura, txt, datetime.now(timezone.utc).isoformat(), marca))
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
    """pautas em ordem de data. Vão as 2 mais antigas (contexto) e as 10 mais recentes (situação atual)."""
    escolhidas = pautas if len(pautas) <= 12 else pautas[:2] + pautas[-10:]
    linhas = _linhas([{"fonte": ", ".join(sorted({i["fonte"] for i in p["itens"]}))[:60], "data": p["data"],
                       "titulo": p["titulo"], "resumo": p.get("resumo", "")} for p in escolhidas], 12)
    doutr = "\n".join(f"- {a['titulo']} ({a['revista']}, {a['edicao']})" for a in artigos[:5])
    return (f"Você escreve a ficha de um tema acompanhado por um portal de notícias tributárias. "
            f"O tema reúne tudo o que cita: {rotulo}. {REGRAS}\n"
            f"Responda exatamente em 4 linhas, cada uma começando com o rótulo indicado:\n"
            f"Nome: (de 2 a 6 palavras, o assunto em linguagem simples, ex.: 'Devedor contumaz')\n"
            f"O que é: (2 a 3 frases: o que a norma ou o fato faz e qual o efeito prático para quem é atingido)\n"
            f"Onde está a discussão: (1 a 2 frases: os pontos em disputa e quem discute)\n"
            f"Situação atual: (1 a 2 frases sobre o estado do assunto hoje, a partir das notícias MAIS RECENTES da lista; "
            f"comece pelo fato, com sujeito claro, ex.: 'O Senado aprovou…', 'O STJ ainda vai julgar…'; não comece pela data "
            f"e não descreva o que uma análise ou um artigo 'apontou')\n"
            f"Total de até 170 palavras.\n\nNotícias do tema, da mais antiga para a mais recente"
            f"{' (as 2 primeiras e as 10 últimas)' if len(pautas) > 12 else ''}:\n{linhas}"
            + (f"\n\nArtigos de revista que tratam do tema:\n{doutr}" if doutr else ""))


def ler_ficha(txt):
    """Transforma as 4 linhas da ficha do tema em campos. Tolera variações pequenas."""
    campos = {}
    for chave, rot in (("nome", r"nome"), ("o_que_e", r"o que [eé]"), ("discussao", r"onde est[aá] a discuss[aã]o"),
                       ("recente", r"(?:situa[cç][aã]o atual|mais recente)")):
        m = re.search(rf"^\s*{rot}\s*:\s*(.+)$", txt or "", re.I | re.M)
        if m:
            campos[chave] = m.group(1).strip().strip("'\"")
    return campos
