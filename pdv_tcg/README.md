# PDV TCG (DeckHub PDV): engenharia reversa e integração com o site

Análise do `PDV_TCG.exe` (339 KB) feita por descompilação com ILSpy. O executável é
um assembly .NET Framework 4.0 sem ofuscação, por isso o código C# foi recuperado
praticamente igual ao original.

## Como o programa funciona

```
PDV_TCG.exe  (WinForms, só a janelinha "O PDV está aberto")
 ├─ HttpListener em http://localhost:8787/   (porta = 1º argumento, padrão 8787)
 │   ├─ /            index.html, app.js, app.css, fiscal.js, entrada.js, pix.js
 │   │                (embutidos no .exe como recursos; é um app web)
 │   └─ /api/<rota>  API JSON (GET = leitura, POST = gravação)
 └─ SQLite via winsqlite3.dll (do próprio Windows) → dados/pdv.db
```

Pastas criadas ao lado do `.exe`:

| Caminho | Conteúdo |
|---|---|
| `dados/pdv.db` | banco SQLite com tudo (journal_mode=TRUNCATE, foreign_keys=ON) |
| `dados/backups/pdv-AAAA-MM-DD.db` | backup diário via `VACUUM INTO`; mantém os 30 mais novos |
| `dados/backups/antes-atualizacao-*.db` | backup feito antes de migrar o esquema |
| `dados/notas/{producao,homologacao}/AAAA-MM/*.xml` | XMLs de NF-e/NFC-e emitidas |

Outros detalhes:

- `PDV_TCG.exe redefinir-dono` gera uma senha provisória para o usuário dono.
- Uma segunda instância só abre o navegador (Mutex `PdvTcg-<porta>` + `GET /api/ping`).
- O servidor escuta **apenas em localhost**. Um site na internet não alcança o PDV
  diretamente; a integração precisa rodar no computador da loja (ver abaixo).

## Banco de dados

O esquema completo, exatamente como o programa o cria, está em [`schema.sql`](schema.sql).

- **Dinheiro**: sempre `INTEGER` em **centavos** (`preco=2990` → R$ 29,90).
- **Datas**: `TEXT` `AAAA-MM-DD HH:MM:SS` na hora local (exceto a tabela `pix`, em UTC ISO).
- Registros raramente são apagados: produtos e clientes usam `ativo=0`.

Tabelas principais:

| Tabela | Para que serve |
|---|---|
| `produtos` | catálogo: `nome, codigo` (EAN/código, único entre ativos), `categoria, jogo, custo, preco, estoque (≥0), minimo, ativo` + fiscais `ncm, cest, cfop, csosn, origem, unidade` |
| `estoque_mov` | histórico de estoque (`qtd` +/-, `motivo`: "Entrada", "Saída", "Contagem", "Comanda N", ...) |
| `clientes`, `cliente_jogos` | clientes e IDs de jogador por jogo |
| `credito_mov` | crédito da loja (saldo = `SUM(valor)`) |
| `comandas`, `itens`, `pagamentos` | vendas. `status`: aberta, fechada, cancelada, estornada. `itens.tipo`: produto, avulso, inscrição |
| `caixas`, `caixa_mov` | abertura/fechamento de caixa, sangria/suprimento |
| `torneios`, `inscricoes`, `premios` | torneios (`status` aberto/...), inscritos e premiação |
| `notas`, `inutilizacoes` | NF-e (55) / NFC-e (65), XML assinado e protocolo |
| `entradas`, `entrada_itens`, `produto_fornecedor` | importação de XML de compra de fornecedor |
| `pix` | cobranças Pix PagBank |
| `usuarios`, `sessoes`, `auditoria`, `config` | acesso (papéis `dono` e `atendente`), sessões, log e configurações |

Formas de pagamento aceitas: `Dinheiro`, `Pix`, `Débito`, `Crédito`, `Crédito da loja`
(e `Pix PagBank` quando o Pix integrado é usado).

## API HTTP (`http://localhost:8787/api/...`)

Autenticação: `POST /api/entrar` com `{"login","senha"}` devolve o cookie
`pdv_<porta>=<token>` (HttpOnly, 7 dias). No banco fica apenas o SHA-256 do token.
Senhas usam PBKDF2-SHA256 com 200.000 iterações (`200000.<sal b64>.<hash b64>`).
Cinco erros de senha bloqueiam o login por 10 minutos.

Regras para chamadas POST: corpo JSON (`Content-Type: application/json`, até 4 MB) e,
se houver cabeçalho `Origin`, ele precisa ser `http://localhost:<porta>`. Cada POST roda
numa transação (`BEGIN IMMEDIATE`) e é registrado na `auditoria`. Erros voltam como
`{"erro": "mensagem"}` (HTTP 400, ou 401 sem sessão).

**GET (leitura)**

| Rota | Retorno |
|---|---|
| `ping` | `{"app":"pdv-tcg"}` (sem login) |
| `eu` | `{"logado", "criar"}` (sem login) |
| `estado` | comandas abertas, clientes, `produtos` ativos, torneios, caixa atual, config. Sem `custo` para atendente |
| `comanda?id=` / `cliente?id=` / `torneio?id=` | detalhes |
| `movimentos?id=<produto>` | últimas 100 movimentações de estoque |
| `relatorio?de=AAAA-MM-DD&ate=AAAA-MM-DD` | vendas, formas, custo, top itens (dono) |
| `equipe`, `entradas`, `fiscal`, `nota?id=` | áreas do dono |
| `xml?id=` / `xmls?de=&ate=&amb=` / `xml_lista` | download de XML/ZIP das notas (dono) |
| `cep?c=` | consulta de CEP |

**POST (gravação)**: `criar_dono, entrar, sair, trocar_senha, usuario, usuario_status,
cliente, cliente_desativar, credito, produto, produto_desativar, estoque, empresa,
fiscal_categoria, comanda, comanda_cancelar, comanda_editar, comanda_dividir,
comanda_juntar, desconto, item, item_qtd, item_editar, pagar, pagamento_remover, estornar,
venda_reabrir, caixa_abrir, caixa_mov, caixa_fechar, caixa_reabrir, torneio,
torneio_status, inscrever, inscricao_cancelar, premiar, sortear, premio_desfazer,
nfe_config, nfe_emitir, nfe_reenviar, nfe_cancelar, nfe_inutilizar, nfe_status,
nfe_contingencia, entrada_ler, entrada_gravar, entrada_desfazer, pix_config, pix_testar,
pix_criar, pix_verificar`. O atendente só pode usar as rotas de venda/caixa; o resto é do dono.

Exemplos de corpo:

```json
POST /api/produto   {"id":0,"nome":"Booster X","codigo":"789...","categoria":"Booster","jogo":"Pokémon","custo":1200,"preco":2990,"estoque":10,"minimo":2}
POST /api/estoque   {"id":5,"tipo":"entrada|saida|contagem","qtd":3,"motivo":"Venda no site"}
```

## Integração com o site: `exportar_site.py`

Gera arquivos estáticos (JSON/CSV) prontos para o site, com **apenas dados públicos**:
nome, código, categoria, jogo, preço, estoque e torneios abertos. Custo, clientes,
caixa, notas fiscais e senhas nunca são exportados.

```bash
# 1) Direto do banco (o PDV pode estar aberto; a leitura é somente leitura e usa snapshot)
python exportar_site.py --db "C:\PDV\dados\pdv.db" --out site_dados --cartas ..\data\cards.json

# 2) Pela API do PDV em execução (use um usuário atendente só para isso)
set PDV_SENHA=...
python exportar_site.py --api http://localhost:8787 --login site --out site_dados
```

Saída em `site_dados/`: `produtos.json`, `produtos.csv`, `torneios.json`, `meta.json`.
Com `--cartas`, cada produto cujo nome ou código tenha o número `NNN/TTT` (ex.:
`M Gallade-EX (100/108)`) é ligado ao catálogo da Liga em `data/cards.json`, recebendo
`liga_card_id`, `liga_edition_id` e `imagem`. Use `--com-zerados` para incluir itens sem estoque.

Para manter o site atualizado, agende o script no Agendador de Tarefas do Windows
(ex.: a cada 15 min) e envie a pasta `site_dados/` para a hospedagem (FTP, `git push`, etc.).

Para gravar no PDV a partir do site (ex.: baixar estoque de uma venda online), o caminho
seguro é um programa no computador da loja que busca os pedidos do site e chama
`POST /api/estoque` com `tipo:"saida"`. Não exponha a porta 8787 na internet.
