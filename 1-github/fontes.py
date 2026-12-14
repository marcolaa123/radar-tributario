"""
Fontes de notícias tributárias.

Cada fonte tem:
  nome      - como aparece no site
  tipo      - "rss" (feed) ou "html" (lê a página de listagem e pega links pelo padrão de URL)
  url       - endereço do feed ou da página de listagem
  padrao    - (só html) expressão regular que um link precisa ter para ser matéria
  peso      - prioridade para escolher o título principal de uma pauta (maior = preferida)
  categoria - "imprensa", "oficial" ou "analise" (escritórios, colunas, artigos)
  so_secao  - (opcional) só aceita links cujo caminho contenha um destes trechos
              (ex.: JOTA tem um feed geral; aqui filtramos /tributos/)

Para incluir os sites da sua lista, copie um bloco e ajuste.
Endereços conferidos em 10/12/2026: o feed geral do JOTA e o RSS da Receita
respondem; Migalhas e Conjur bloquearam a leitura automática do feed no teste,
por isso entram pela página de listagem (modo html). Rode `python agregador.py --testar-fontes`
na sua máquina para ver quais respondem daí.
"""

FONTES = [
    # ---------- imprensa jurídica ----------
    {
        "nome": "JOTA",
        "tipo": "rss",
        "url": "https://www.jota.info/feed",
        "peso": 5,
        "categoria": "imprensa",
        # o feed é geral; ficam só tributos e coberturas que o filtro de palavras aprovar
        "so_secao": ["/tributos/", "/coberturas-especiais/", "/legislativo/", "/stf/", "/opiniao-e-analise/"],
    },
    {
        "nome": "Migalhas",
        "tipo": "html",
        "url": "https://www.migalhas.com.br/quentes",
        "padrao": r"migalhas\.com\.br/quentes/\d+/",
        "peso": 5,
        "categoria": "imprensa",
    },
    {
        "nome": "Migalhas de Peso",
        "tipo": "html",
        "url": "https://www.migalhas.com.br/depeso",
        "padrao": r"migalhas\.com\.br/depeso/\d+/",
        "peso": 2,
        "categoria": "analise",
    },
    {
        "nome": "Conjur",
        "tipo": "html",
        "url": "https://www.conjur.com.br/secoes/tributario/",
        "padrao": r"conjur\.com\.br/\d{4}-[a-z]{3}-\d{2}/",
        "peso": 5,
        "categoria": "imprensa",
    },
    # ---------- fontes oficiais ----------
    {
        "nome": "Receita Federal",
        "tipo": "rss",
        "url": "https://www.gov.br/receitafederal/pt-br/assuntos/noticias/RSS",
        "peso": 4,
        "categoria": "oficial",
    },
    {
        "nome": "Ministério da Fazenda",
        "tipo": "html",
        "url": "https://www.gov.br/fazenda/pt-br/assuntos/noticias",
        "padrao": r"gov\.br/fazenda/pt-br/assuntos/noticias/\d{4}/",
        "peso": 4,
        "categoria": "oficial",
    },
    {
        "nome": "Agência Senado",
        "tipo": "html",
        "url": "https://www12.senado.leg.br/noticias/ultimas",
        "padrao": r"senado\.leg\.br/noticias/materias/\d{4}/\d{2}/\d{2}/",
        "peso": 4,
        "categoria": "oficial",
    },
    {
        "nome": "Agência Câmara",
        "tipo": "html",
        "url": "https://www.camara.leg.br/noticias/ultimas",
        "padrao": r"camara\.leg\.br/noticias/\d+-",
        "peso": 4,
        "categoria": "oficial",
    },
]

# Palavras que fazem uma matéria contar como tributária (sem acento, minúsculas).
# Basta UMA aparecer no título ou no resumo.
PALAVRAS_TRIBUTARIAS = [
    "tribut", "imposto", "contribuinte", "fisco", "fiscal", "fiscais", "reforma tributaria",
    "icms", "iss ", "ibs", "cbs", "ipi", "irpj", "irpf", "csll", "pis", "cofins",
    "itbi", "itcmd", "iptu", "ipva", "simples nacional", "imposto seletivo",
    "carf", "pgfn", "receita federal", "cgibs", "comite gestor", "sefaz",
    "execucao fiscal", "divida ativa", "transacao tributaria", "devedor contumaz",
    "lc 214", "lei complementar 214", "split payment", "dere", "nf-e", "aliquota",
    "credito presumido", "beneficio fiscal", "incentivo fiscal", "renuncia de receita",
]

# Palavras que derrubam falsos positivos ("fiscal" de contrato, "fiscalização" sanitária etc.)
PALAVRAS_EXCLUIR = ["fiscal de contrato", "fiscalizacao sanitaria", "conselho fiscal da"]

# ---------- canais do YouTube ----------
# handle = o @ do canal, sem o @.
# filtrar = True: só entram vídeos com assunto tributário (canais de temas variados).
#           False: entram todos (canais 100% tributários).
YOUTUBE = [
    {"nome": "IBET",                        "handle": "IBETBRASIL",                   "filtrar": False},
    {"nome": "IBDT",                        "handle": "IBDTvideo",                    "filtrar": False},
    {"nome": "ABAT",                        "handle": "associacaobrasileiradeadvo909", "filtrar": False},
    {"nome": "Ágora Fiscal",                "handle": "agorafiscal",                  "filtrar": False},
    {"nome": "AGET Goiás",                  "handle": "AGETGO",                       "filtrar": False},
    {"nome": "Flávia Holanda Gaeta",        "handle": "gaetaflavia",                  "filtrar": False},
    {"nome": "Prof. Gabriel Quintanilha",   "handle": "ProfessorGabrielQuintanilha",  "filtrar": False},
    {"nome": "Auditor Jefferson Valentin",  "handle": "jefferson.valentin",           "filtrar": False},
    {"nome": "JOTA (vídeos)",               "handle": "jotalive",                     "filtrar": True},
    {"nome": "IDP",                         "handle": "sejaidp",                      "filtrar": True},
    {"nome": "Aprendendo Contabilidade",    "handle": "AprendendoContabilidade",      "filtrar": True},
    {"nome": "Plano Estoico",               "handle": "PlanoEstoico",                 "filtrar": True},
]

# ---------- revistas (artigos) ----------
# oai = endereço do canal OAI-PMH do OJS (padrão: .../index.php/SIGLA/oai)
REVISTAS = [
    {"sigla": "RDTA", "nome": "Revista Direito Tributário Atual",
     "oai": "https://revista.ibdt.org.br/index.php/RDTA/oai"},
    {"sigla": "RDTI-Atual", "nome": "Revista de Direito Tributário Internacional Atual",
     "oai": "https://revista.ibdt.org.br/index.php/RDTIAtual/oai"},
]
