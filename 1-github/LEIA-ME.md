# Radar tributário: agregador de notícias

Este agregador junta notícias de Direito Tributário de vários sites. Quando JOTA, Migalhas e Conjur
dão o mesmo fato, ele mostra **uma pauta só**, e as fontes ficam listadas embaixo dela.

## Arquivos

| Arquivo | Para que serve |
|---|---|
| `fontes.py` | Lista de sites e palavras-chave. **É aqui que você inclui os sites da sua lista.** |
| `agregador.py` | Coleta as notícias, filtra, agrupa e gera `noticias.json` e `index.html`. |
| `site/modelo.html` | O layout da página. O agregador coloca os dados dentro dele. |
| `teste/` | 20 notícias reais para conferir o agrupamento (`python teste/teste_agrupamento.py`). |

## Como rodar (em casa, não no computador do TJ)

```
pip install feedparser requests beautifulsoup4
python agregador.py --testar-fontes     # mostra quais sites respondem
python agregador.py                     # coleta e gera noticias.json + index.html
```

Para atualizar sozinho, agende o comando a cada 2 horas: no Windows, pelo Agendador de Tarefas;
no Linux ou Mac, pelo cron. Também dá para rodar de graça no GitHub Actions e publicar o
`index.html` no GitHub Pages.

## Como ele decide que duas notícias são o mesmo fato

1. **Janela de 4 dias.** Notícias com mais de 4 dias de distância nunca viram a mesma pauta.
2. **Texto parecido.** O agregador compara título e resumo com TF-IDF. Siglas e nomes por extenso contam
   como a mesma coisa ("CBS" = "Contribuição sobre Bens e Serviços"). Números como "10,5%" e "2027"
   ajudam a identificar o fato.
3. **Mesma norma ou processo.** Se as duas citam o mesmo *Decreto 13.194*, *Tema 1.348*, *ADI 7.943* ou *MP 1.399*,
   basta um pouco de texto em comum. Leis amplas (LC 214, EC 132) aparecem em quase tudo
   e por isso exigem mais semelhança de texto.
4. **Título da pauta.** Vem da fonte de maior peso em `fontes.py`. As análises de escritórios e as colunas
   entram na pauta, mas não dão o título.

**Dossiê** é o nível acima da pauta. Junta, ao longo dos meses, todas as pautas que citam a mesma norma
ou processo. A *LC 225/2026*, por exemplo, liga a regulamentação de março às notícias de dezembro.

Para deixar o agrupamento mais rígido, aumente `LIMIAR_TEXTO` no topo de `agregador.py`. Para deixá-lo
mais solto, diminua esse valor.

## Cuidados

- A página mostra só o título, um resumo curto e o **link para o site de origem**. Ela nunca copia o texto inteiro.
  Matérias exclusivas para assinantes (JOTA PRO, por exemplo) continuam lá.
- O agregador espera 1 segundo entre as páginas que abre e se identifica como agregador pessoal.
- Migalhas e Conjur bloquearam a leitura automática nos testes daqui. Por isso entram pela página de
  listagem, e talvez seja preciso ajustar o `padrao` de cada um quando você rodar em casa.
