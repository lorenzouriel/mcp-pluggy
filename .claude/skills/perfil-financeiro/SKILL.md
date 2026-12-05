---
name: perfil-financeiro
description: Entrevista de configuração que monta as dimensões do perfil financeiro em profile/*.yml — regras de leitura, contas fixas, orçamento, metas e investimentos — perguntando só o que o Open Finance não responde. Use quando o usuário quiser configurar ou iniciar o app, revisar ou corrigir o perfil, cadastrar uma meta, definir orçamento, ou quando perguntar "quais contas fixas eu tenho", "quanto eu gasto por mês", "qual é a minha renda", "o que é um orçamento fixo", "preciso cadastrar meus gastos", ou em inglês "set up my finances", "define my budget", "which bills do I have".
---

# Perfil financeiro

Monta `profile/`: cinco arquivos com o que o Open Finance não responde.

## O modelo

**`profile/` é dimensão e plano. O Pluggy é o fato.**

**Fato** é o que aconteceu: lançamento, saldo, fatura, posição, limite, parcela, aporte.
Tem data e tem valor, e é **consultado a cada pergunta** — nunca copiado.

**Dimensão** é o que aquilo significa: que esta entrada é transferência e não renda, que
este débito é assinatura e não obrigação, que aquele CDB é a entrada do apartamento.

**Plano** é o que ainda não aconteceu: teto, alvo, alocação-alvo, aporte pretendido. O
Open Finance nunca vai ter, porque é decisão.

Valor copiado para o perfil envelhece em silêncio. Ninguém revalida um número que já está
escrito.

### Renda e gasto não são arquivos

**Não existe `earnings.yml` nem `expenses.yml`.** Renda e gasto são fato: entram pela
consulta, todas as vezes.

O erro a não repetir é nomear o perfil por entidade de fato. Um arquivo chamado
`expenses.yml` convida a próxima sessão a escrever gasto dentro dele, e aí existem duas
verdades sobre novembro.

O que não era derivável de renda e gasto virou regra em `rules.yml`: as entradas que
**não** são renda, as categorias erradas, os rateios.

### Os cinco arquivos

| Arquivo | Guarda | Por que existe |
|---|---|---|
| `rules.yml` | correções e políticas sobre o que o Pluggy devolve | o Pluggy erra categoria e não sabe de rateio |
| `bills.yml` | as obrigações recorrentes: vencimento, previsto, essencial | o fato tem lançamento, não tem "obrigação" |
| `budgets.yml` | tetos por categoria | plano |
| `goals.yml` | metas com alvo, prazo e lastro | plano |
| `investments.yml` | alocação-alvo e regras próprias | plano |

### O teste, antes de escrever qualquer campo

> Uma chamada ao Pluggy responde isto?

**Sim → não escreva.** Nem "só para conferir depois".
**Não → é dimensão ou plano.** Escreva.

| Pergunta | O que é | Vai para o perfil? |
|---|---|---|
| quanto é o aluguel | fato: débito recorrente | não |
| o aluguel é essencial | dimensão | **sim** |
| quanto saiu de energia em novembro | fato | não |
| até quanto ele *espera* gastar de energia | plano: declaração | **sim** |
| que o condomínio é dividido pela metade | dimensão: rateio | **sim** |
| quanto gastei em mercado | fato | não |
| quanto eu *quero* gastar em mercado | plano | **sim** |
| qual é a minha renda | fato: entradas do extrato | não |
| que aquela entrada é transferência, não renda | dimensão | **sim** |
| limite, fechamento e vencimento do cartão | fato: `list_accounts` | não |
| qual conta paga o cartão | dimensão: chave | **sim** |
| quanto rendeu o CDB | fato | não |
| que aquele CDB é a reserva e é intocável | dimensão: chave + regra | **sim** |

### As duas exceções, e elas doem

Fato **sem sistema de origem**. O Open Finance não vê espécie nem corretora no exterior.
Ali o perfil é a única fonte, então o valor fica:

- `invisiveis` em `bills.yml` — o que se paga em espécie ou por terceiro
- `fora_do_pluggy` em `investments.yml` — cripto em carteira própria, corretora lá fora

Todo valor nesses dois blocos leva `atualizado_em` e é dívida técnica: número que ninguém
vai atualizar. Mantenha curtos, e na revisão mensal pergunte por eles — não se denunciam.

### Chave que junta

Dimensão que não junta com o fato é linha órfã: nunca entra num relatório, e sem erro.

- `casa_com` — substring que casa na descrição do lançamento
- `conta` / `pago_de` — nome da conta como vem em `list_accounts`
- `lastreada_em` — nome da posição como vem em `list_investments`

**Teste a chave quando escrever.** Consulte e conte quantas linhas casam. Zero é erro de
chave, não ausência de gasto — e um `casa_com` errado faz a conta desaparecer do orçamento
sem erro nenhum. Diga ao usuário em vez de gravar no escuro.

## O princípio da entrevista

**Nunca pergunte o que o Pluggy responde.** É o teste acima, virado para a conversa.

Perguntar "quanto você gasta em mercado?" gasta a paciência do usuário com um número que
está a uma chamada de distância — e a resposta dele vem errada, a do extrato não.

**Consultar não é gravar.** Você precisa levantar a renda no extrato para propor um teto
de orçamento, e isso é certo. Só não escreva o resultado em arquivo nenhum.

## Antes de começar

1. **`list_connections`.** Conexão degradada = fato incompleto, e dimensão escrita sobre
   fato incompleto fica plausível e errada. Avise e pergunte se continua.
2. **`ls profile/`.** O que já existe não é refeito. O skill é retomável.
3. **Veja quais ferramentas existem** antes de prometer derivar. Hoje só
   `list_connections` está pronta; as outras estão no `PLAN.md`.

## A ordem

```
rules → bills → budgets → goals → investments
```

`rules` primeiro porque tudo depois é lido através dele: sem `nao_e_renda`, a renda que
ancora o orçamento vem dobrada. Teto sem renda e sem contas fixas é chute; meta sem
orçamento não tem de onde sair o aporte.

Mesmo que o pedido seja "define meu orçamento", passe por `rules` e `bills` primeiro —
rápido, e dizendo por quê.

## Um domínio por vez, com parada

1. **Consulte o fato.** Levante os candidatos no extrato.
2. **Proponha a dimensão.** Tabela curta, já classificada com seu melhor palpite.
   "Estes seis parecem contas fixas, o que está errado?" rende muito mais que "liste suas
   contas fixas".
3. **Pergunte só as lacunas.** Máximo três por rodada.
4. **Teste as chaves.** Cada `casa_com` casa com quantas linhas?
5. **Escreva o arquivo.** Ao fim do domínio, não ao fim de tudo.
6. **Pare.** Mostre o que escreveu e espere.

Os modelos em `profile/example/` são o esquema. Leia o do domínio antes de escrever.

## 1. Regras de leitura → `profile/rules.yml`

Fato: `list_transactions` (entradas e saídas, 6 meses), `list_categories`, `list_accounts`.

O arquivo mais puramente dimensional dos cinco: zero valores.

| Dimensão — fica no perfil | Fato — vem do Pluggy |
|---|---|
| que aquela entrada é transferência, não renda | cada entrada, com valor e data |
| quais categorias ele considera essenciais | cada transação, com categoria e merchant |
| onde a categoria do Pluggy está errada | a média por categoria |
| que fração de um gasto é dele (rateio) | o valor do gasto |
| qual conta conectada não é pessoal | os saldos de todas |
| parcelamento conta como caixa ou competência | as parcelas |

Perguntar:
- Destas entradas recorrentes, quais **não** são renda? Transferência sua, reembolso,
  empréstimo recebido.
- Destas categorias, quais são essenciais?
- Algum gasto vem na categoria errada?
- Algum é dividido ou reembolsado? (vira `nao_e_meu` com a fração)
- Parcelamento conta como **caixa** (R$250 no mês da parcela) ou **competência**
  (R$3.000 na compra)? Decida uma vez, aqui, ou dois relatórios discordam por 12x.

**Cuidado:** entrada recorrente de valor redondo entre duas contas dele é quase sempre
transferência. Sem a regra, a renda do mês vem dobrada e o orçamento sai folgado.

**Não pergunte a renda.** Você a consulta, mostra, e pergunta só o que subtrair dela.

## 2. Contas fixas → `profile/bills.yml`

Fato: `list_transactions` (recorrentes), `list_credit_card_bills`, `list_loans`,
`list_accounts` (cartões).

A única dimensão que declara **entidade nova**: o fato tem lançamento, não tem "obrigação
mensal". É por isso que este arquivo existe e `expenses.yml` não.

| Dimensão — fica no perfil | Fato — vem do Pluggy |
|---|---|
| que o débito é obrigação, assinatura ou imposto | o valor pago, e quanto ele varia |
| até quanto vai por mês (`previsto`), e o vencimento | a data em que foi pago |
| se é essencial ou cancelável | quanto do previsto já foi consumido |
| de qual conta sai | fechamento, vencimento e limite do cartão |
| quando o contrato acaba | quantas parcelas faltam |
| as contas que o Pluggy **não** vê | — |

Perguntar:
- Para cada obrigação: vencimento e **até quanto vai por mês**?
- Destes recorrentes, quais são essenciais e quais dá para cortar?
- Qual é obrigação contratual e qual é assinatura que você cancela amanhã?
- O que você paga que **não** aparece aqui? Espécie, outro banco, alguém paga por você.
- Algum tem data de fim?

**Pergunte o previsto, nunca o realizado.** "Até quanto vai por mês?" é declaração do
cliente e o Pluggy não responde — grave. "Quanto foi em novembro?" é fato — consulte.

O erro a evitar é `previsto` virar cache do pago: na primeira conta de valor fixo os dois
coincidem, e a tentação é atualizar o previsto todo mês com o que saiu. Aí o estouro nunca
aparece, porque o teto persegue o gasto. **`previsto` só muda quando o cliente decide**, e
o valor antigo desce para `historico:`.

**Não pergunte se o valor varia.** Isso o extrato responde, e melhor.

**`previsto` é sempre o que sai da conta, nunca a parte dele.** Condomínio de R$820
dividido pela metade tem `previsto: 820.00` em `bills.yml` e `rateio: 0.5` em `rules.yml`.
Pré-aplicar o rateio no previsto parece mais limpo e quebra a conciliação: o extrato tem
uma linha de 820 e o previsto diria 410, então todo mês acusa estouro de 100%. O previsto
se compara com o lançamento; o custo dele sai do rateio, depois.

**Cuidado:** as contas invisíveis são o buraco mais comum. Orçamento sem elas fecha no
papel e estoura na vida.

## 3. Orçamento → `profile/budgets.yml`

Fato: `list_transactions`, média por categoria, lida através de `rules.yml`.

| Plano — fica no perfil | Fato — vem do Pluggy |
|---|---|
| o teto que ele decide | a média e a variação histórica |
| se o teto é rígido ou referência | o realizado do mês |
| desde quando o teto vale | quanto do teto já foi consumido |
| quanto poupar antes de orçar o resto | o aporte que de fato saiu |

Perguntar:
- Para cada categoria relevante: a média é X, qual vai ser o teto?
- Rígido ou referência?
- Quanto sai para poupança **antes** do resto, e em que dia?

**Mostre a média antes de pedir o teto, sempre.** Teto pedido sem âncora vem otimista e
estoura no primeiro mês. Mas **não grave a média** — é fato, consulta-se de novo.

**Não orce tudo.** Cinco ou seis categorias que concentram o gasto discricionário. Vinte
tetos ninguém acompanha.

**Grão diferente de `bills.yml`, e não somam.** `bills.yml` tem teto por obrigação
nomeada (`previsto` do aluguel); `budgets.yml` tem teto por categoria do Pluggy. Pôr
Housing em `budgets.yml` com o aluguel já em `bills.yml` conta o mesmo gasto duas vezes.
Orce as categorias do gasto discricionário, que é onde não há obrigação cadastrada.

## 4. Metas → `profile/goals.yml`

Fato: `list_accounts`, `list_investments`.

| Plano e dimensão — fica no perfil | Fato — vem do Pluggy |
|---|---|
| o alvo, ou a regra que o calcula | saldo e posição de hoje |
| o prazo e a prioridade | o progresso da meta |
| qual posição lastreia qual meta | o aporte realizado |
| que a posição é intocável | o rendimento |

Perguntar:
- Qual é a meta, de quanto e até quando?
- De qual conta ou investimento ela sai?
- Prioridade entre as metas?

**Prefira a regra ao número.** Reserva de emergência é `alvo_em_meses_de_custo: 6`, não
`alvo: 42000` — o custo fixo sai de `bills.yml` cruzado com o extrato, e o alvo se
recalcula quando o aluguel sobe. Use `alvo` absoluto só quando nada o deriva: preço de
imóvel, dívida fora do Open Finance.

Depois de escrever, **confira a viabilidade com código**: aporte × meses até o prazo vs.
alvo. Se não fecha, diga de quanto é a diferença e qual das três variáveis ele quer mexer.
Não grave meta impossível em silêncio.

## 5. Investimentos → `profile/investments.yml`

Fato: `list_investments`, `list_investment_transactions`.

| Plano — fica no perfil | Fato — vem do Pluggy |
|---|---|
| a alocação-alvo em percentual | as posições e seus valores |
| o perfil de risco e as regras próprias | a alocação atual |
| quanto pretende aportar | aportes e resgates realizados |
| o que está fora do Open Finance | — |

Perguntar:
- Qual é a alocação-alvo em percentual?
- Quanto pretende aportar por mês, em que dia?
- Alguma regra que toda sugestão deve respeitar?
- Posição fora das contas conectadas?

**Sem `fora_do_pluggy`, todo percentual está errado** — e erra para mais na classe que
está conectada.

## Procedência

Toda linha de dimensão leva `origem` e `confirmado_em`:

- `proposto` — o skill inferiu do extrato, o usuário não olhou
- `confirmado` — o skill propôs, o usuário validou
- `informado` — o usuário ditou, sem lastro no extrato

Uma sessão futura precisa saber em que linha confiar e qual reconferir. Sem isso, um
palpite de hoje vira fato em janeiro.

## Dimensão muda: guarde desde quando

Teto e meta mudam, e comparar março com um teto que só passou a valer em novembro dá
resultado errado com cara de certo.

Em `bills.yml` (`previsto`), `budgets.yml` (`teto`) e `goals.yml` (`alvo`), a linha atual
leva `desde:` e o valor antigo desce para `historico:` com `desde`/`ate`. Um mês passado se
compara com o número que valia nele.

Em `rules.yml`, sobrescrever basta. Obrigação que deixou de existir ganha `ativa: false`
em vez de ser apagada, para que mês antigo continue fazendo sentido.

## Quando a ferramenta não existe

Só `list_connections` está pronta. Sem a tabela fato:

- **Não invente valor derivado.** Média sem extrato é invenção. Campo vazio é melhor.
- **Não é possível testar chave.** Grave `casa_com` como `informado` e avise que precisa
  de conferência quando `list_transactions` existir.
- Pergunte direto o que for dimensão ou plano, grave `origem: informado`, e diga o que
  ficou sem lastro.
- `ofx_transactions`, quando existir, serve de fato a partir de um extrato exportado.

## Perguntas conceituais

Curto, e já emende a pergunta de volta.

**Teto vs. média:** a média é fato, o Pluggy calcula. O teto é decisão sua para daqui para
frente. Orçamento igual à média não muda nada — é retrato com outro nome.

**Obrigação vs. assinatura:** obrigação você deve por contrato (aluguel). Assinatura é
recorrente e cancelável amanhã (streaming). A diferença importa quando o mês aperta. Se
varia de valor ou não é outra coisa, e o extrato responde.

**Reserva de emergência:** custo fixo mensal × 3 a 6 meses, em liquidez diária. Não é meta
de rendimento, é meta de não vender nada com pressa.

**Caixa vs. competência:** R$3.000 em 12x é R$250 por mês (caixa) ou R$3.000 no mês da
compra (competência). As duas estão certas e diferem 12x. O perfil escolhe uma.

**Meta lastreada:** meta ligada à posição onde o dinheiro está. Sem lastro, duas metas
apontam para o mesmo saldo e as duas parecem financiadas.

## Depois do setup

- `profile/` é a dimensão de qualquer pergunta financeira: leia os arquivos relevantes e
  consulte o fato no Pluggy na mesma resposta. Nenhum dos dois sozinho responde.
- **"Qual é a minha renda?" e "quanto gastei?" são consulta, não leitura de perfil.**
  Extrato filtrado por `rules.yml`, sempre.
- **Revisão mensal:** realizado vs. `budgets.yml`, posições vs. `investments.yml`. Teto
  estourado três meses seguidos é teto errado, não falta de disciplina.
- Pergunte pelos blocos de exceção (`invisiveis`, `fora_do_pluggy`): são os únicos valores
  do perfil, e os únicos que apodrecem sem avisar.
- `profile/*.yml` é gitignored. Só `profile/example/` é versionado.
