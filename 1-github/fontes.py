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
        "so_secao": ["/tributos/", "/tributos-e-empresas/", "/coberturas-especiais/", "/legislativo/", "/stf/", "/opiniao-e-analise/"],
        "secoes_integrais": ["/tributos/", "/tributos-e-empresas/"],   # entram sem precisar do filtro de palavras
        "secoes_analise": ["/opiniao-e-analise/"],                     # colunas e artigos de opinião: marcados como Análise
        # mapas do site (sitemaps): histórico completo e notícias de outras seções
        "sitemap_noticias": "https://sitemap.jota.info/sitemap-google-news.xml",
        "sitemap_mensal": "https://sitemap.jota.info/posts/{ano}/sitemap-post-{mes}-{ano}.xml",
        "historico_desde": "2023-01",
    },
    {
        "nome": "Migalhas",
        "tipo": "html",
        "url": "https://www.migalhas.com.br/quentes",
        "padrao": r"migalhas\.com\.br/quentes/\d+/",
        # histórico: mapas numerados do site (1 = mais novo); serve também ao Migalhas de Peso
        "historico": {"tipo": "sitemap_numerado", "url": "https://www.migalhas.com.br/sitemap-{n}.xml", "max": 60},
        "peso": 5,
        "categoria": "imprensa",
    },
    {
        "nome": "Migalhas de Peso",
        "tipo": "html",
        "url": "https://www.migalhas.com.br/depeso",
        "padrao": r"migalhas\.com\.br/depeso/\d+/",
        "desde": "2025-01-01",          # artigos de opinião: só de 2025 em diante
        "peso": 2,
        "categoria": "analise",
    },
    {
        "nome": "Conjur",
        "tipo": "html",
        "url": "https://www.conjur.com.br/secoes/tributario/",
        "padrao": r"conjur\.com\.br/\d{4}-[a-z]{3}-\d{2}/",
        "secoes_integrais": ["conjur.com.br/"],   # só entra o que vem da categoria Tributário
        # histórico: API do WordPress da Conjur, categoria Tributário (id 22331), já com título e resumo
        "historico": {"tipo": "wp_api", "url": "https://www.conjur.com.br/wp-json/wp/v2/posts", "categoria": 22331},
        "peso": 5,
        "categoria": "imprensa",
    },
    # ---------- fontes oficiais ----------
    {
        "nome": "Receita Federal",
        "tipo": "rss",
        "url": "https://www.gov.br/receitafederal/pt-br/assuntos/noticias/RSS",
        "padrao": r"gov\.br/receitafederal/pt-br/assuntos/noticias/",
        # operações policiais/aduaneiras de rotina ficam de fora; o aduaneiro normativo (II, drawback, classificação) continua
        "excluir": r"\b(apreen\w*|contrabando|descaminho|cocaina|maconha|entorpecentes?|drogas?|armas?|municao|municoes)\b|cigarros? (ilega|contraband)|operacao .*fronteira|destinacao de .*(itens|mercadorias)|doacao de mercadorias|leilao de mercadorias",
        "historico": {"tipo": "arquivo_mensal", "url": "https://www.gov.br/receitafederal/pt-br/assuntos/noticias/{ano}/{mes}", "passo": 30},
        "peso": 4,
        "categoria": "oficial",
    },
    {
        "nome": "Ministério da Fazenda",
        "tipo": "html",
        "url": "https://www.gov.br/fazenda/pt-br/assuntos/noticias",
        "padrao": r"gov\.br/fazenda/pt-br/assuntos/noticias/\d{4}/",
        "historico": {"tipo": "arquivo_mensal", "url": "https://www.gov.br/fazenda/pt-br/assuntos/noticias/{ano}/{mes}", "passo": 20},
        "peso": 4,
        "categoria": "oficial",
    },
    {
        "nome": "Agência Senado",
        "tipo": "html",
        "url": "https://www12.senado.leg.br/noticias/ultimas",
        "padrao": r"senado\.leg\.br/noticias/materias/\d{4}/\d{2}/\d{2}/",
        "historico": {"tipo": "paginas", "url": "https://www12.senado.leg.br/noticias/ultimas/{n}", "inicio": 2},
        "peso": 4,
        "categoria": "oficial",
    },
    {
        "nome": "Agência Câmara",
        "tipo": "html",
        "url": "https://www.camara.leg.br/noticias/ultimas",
        "padrao": r"camara\.leg\.br/noticias/\d+-",
        "historico": {"tipo": "paginas", "url": "https://www.camara.leg.br/noticias/ultimas?pagina={n}", "inicio": 2},
        "peso": 4,
        "categoria": "oficial",
    },
    # ---------- Minas Gerais ----------
    {
        "nome": "SEF/MG",
        "tipo": "html",
        "url": "https://www.fazenda.mg.gov.br/noticias/",
        "padrao": r"fazenda\.mg\.gov\.br/noticias/\d{4}/\d{4}\.\d{2}\.\d{2}_",
        # campanhas e prêmios da Nota Fiscal Mineira não são Direito Tributário
        "excluir": r"\b(premio|premiad\w*|sorteio|sorteados?|ganhador\w*|revista comemorativa|aniversario|135 anos)\b",
        "peso": 4,
        "categoria": "oficial",
    },
    {
        "nome": "TJMG",
        "tipo": "html",
        "url": "https://www.tjmg.jus.br/portal-tjmg/noticias/",
        "padrao": r"tjmg\.jus\.br/portal-tjmg/noticias/[^/]+\.htm",
        "peso": 4,
        "categoria": "oficial",
    },
    {
        "nome": "ALMG",
        "tipo": "html",
        "url": "https://www.almg.gov.br/comunicacao/noticias/",
        "padrao": r"almg\.gov\.br/comunicacao/noticias/arquivos/",
        "historico": {"tipo": "paginas", "url": "https://www.almg.gov.br/comunicacao/noticias/index.html?reloaded&sort=instancedate_dt+desc&page={n}", "inicio": 2},
        "peso": 3,
        "categoria": "oficial",
    },
]

# Palavras que fazem uma matéria contar como tributária (sem acento, minúsculas).
# Basta UMA aparecer no título ou no resumo.
PALAVRAS_TRIBUTARIAS = [
    # termos de até 5 letras só contam como palavra inteira (ex.: "pis" não pega "piscina");
    # termos maiores contam também como começo de palavra (ex.: "tribut" pega tributo, tributária…)
    "tribut", "imposto", "contribuinte", "fisco", "reforma tributaria",
    "icms", "iss", "ibs", "cbs", "ipi", "irpj", "irpf", "csll", "pis", "cofins", "cide", "iof",
    "itbi", "itcmd", "iptu", "ipva", "simples nacional", "imposto seletivo",
    "carf", "pgfn", "receita federal", "cgibs", "comite gestor do ibs", "sefaz",
    "execucao fiscal", "execucoes fiscais", "divida ativa", "transacao tributaria", "devedor contumaz",
    "lc 214", "lei complementar 214", "split payment", "aliquota",
    "credito presumido", "creditos fiscais", "credito fiscal", "beneficio fiscal", "beneficios fiscais",
    "incentivo fiscal", "incentivos fiscais", "guerra fiscal", "nota fiscal", "renuncia de receita",
    "lucro presumido", "lucro real", "planejamento tributario", "elisao", "evasao fiscal", "sonegacao",
    "base de calculo", "fato gerador", "isencao", "imunidade tributaria", "substituicao tributaria",
    "drawback", "imposto de renda", "contribuicao previdenciaria", "contribuicoes previdenciarias", "taxa de fiscalizacao",
]
# Direito Financeiro/Econômico: só entra quando tem pertinência com tributos. Estas palavras valem meio ponto;
# a matéria precisa de 1 palavra tributária acima OU de 2 destas (ex.: "arrecadação" + "ajuste fiscal").
# "fiscal" sozinho não basta: pega "PEC do ajuste fiscal permite doação a campanhas" (política, não tributo).
PALAVRAS_FINANCEIRAS = [
    "fiscal", "fiscais", "arrecadacao", "receita publica", "orcamento", "orcamentaria", "arcabouco fiscal",
    "responsabilidade fiscal", "precatorio", "precatorios", "divida publica", "gasto tributario", "gastos tributarios",
    "fundo de participacao", "repasse", "federalismo fiscal", "compensacao financeira", "royalties",
]

# Palavras que derrubam falsos positivos
PALAVRAS_EXCLUIR = ["fiscal de contrato", "fiscalizacao sanitaria", "conselho fiscal da"]

# ---------- canais do YouTube ----------
# handle = o @ do canal, sem o @.
# filtrar = True: só entram vídeos com assunto tributário (canais de temas variados).
#           False: entram todos (canais 100% tributários).
YOUTUBE = [
    {"nome": "IBET",                        "handle": "IBETBRASIL",                   "filtrar": False},
    {"nome": "IBDT",                        "handle": "IBDTvideo",                    "filtrar": False},
    {"nome": "ABAT",                        "handle": "associacaobrasileiradeadvo9093", "filtrar": False},
    {"nome": "Ágora Fiscal",                "handle": "agorafiscal",                  "filtrar": False},
    {"nome": "AGET Goiás",                  "handle": "AGETGO",                       "filtrar": False},
    {"nome": "Flávia Holanda Gaeta",        "handle": "gaetaflavia",                  "filtrar": False},
    {"nome": "Prof. Gabriel Quintanilha",   "handle": "ProfessorGabrielQuintanilha",  "filtrar": False},
    {"nome": "Auditor Jefferson Valentin",  "handle": "jefferson.valentin",           "filtrar": False},
    {"nome": "Prof. Mateus Pontalti",       "handle": "prof.pontalti",                "filtrar": False},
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
    {"sigla": "RFPTD", "nome": "Revista de Finanças Públicas, Tributação e Desenvolvimento (UERJ)",
     "oai": "https://www.e-publicacoes.uerj.br/index.php/rfptd/oai"},
    {"sigla": "RDTF", "nome": "Revista de Direito Tributário e Financeiro (CONPEDI)",
     "oai": "https://www.indexlaw.org/index.php/direitotributario/oai"},
    {"sigla": "RDT-APET", "nome": "Revista de Direito Tributário da APET",
     "oai": "https://revistas.apet.org.br/index.php/rdta/oai"},
]
