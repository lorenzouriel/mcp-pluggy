---
name: conectar-pluggy
description: Passo a passo para conectar contas bancárias ao Pluggy (Meu Pluggy + Dashboard) e obter as credenciais que o pluggy-mcp precisa. Use quando o usuário perguntar como conectar o banco, como ligar/configurar o Pluggy, onde achar Client ID / Client Secret ou itemId, por que a API responde lista vazia, por que a conexão não aparece, ou em inglês "how do I connect my bank", "pluggy setup", "where do I get the client secret", "API returns empty list".
---

# Conectar o Pluggy

Seis passos no Pluggy, mais um neste repositório. Nenhum depende de aprovação da Pluggy —
é cadastro próprio, uso pessoal.

A ordem importa: Meu Pluggy é onde os bancos entram, o Dashboard é onde a aplicação
e as credenciais vivem, e o conector **MeuPluggy** é a ponte entre os dois.

## 1. Conta no Meu Pluggy

[meu.pluggy.ai](https://meu.pluggy.ai) — e-mail e senha. Sem convite, sem aprovação.

## 2. Conectar os bancos

Dentro do Meu Pluggy: **Conectar Minha Conta** → escolha o banco. Repita para cada banco.

Você será levado ao site ou app do banco para autorizar o compartilhamento pelo Open
Finance. Vá até o fim da tela do banco e espere voltar ao Meu Pluggy.

**É aqui que 90% das falhas acontecem:** a pessoa volta achando que conectou, mas não
concluiu a autorização no banco. Se a conta não aparece no Meu Pluggy, ela não foi
conectada. Refaça.

Deu certo se: a conta aparece na lista do Meu Pluggy com saldo e extrato.

## 3. Conta no Dashboard

[dashboard.pluggy.ai](https://dashboard.pluggy.ai) — de preferência com o mesmo e-mail do
passo 1.

O aviso de teste de 15 dias aparece, mas não afeta o uso pessoal. Ignore.

## 4. Criar uma aplicação

Uma só basta, mesmo com vários bancos: todas as contas do passo 2 entram nela.

## 5. Copiar Client ID e Client Secret

Aba **Aplicação**. Se o Client Secret aparecer vazio ou truncado na tela inicial, abra
essa aba — é nela que vem completo.

As duas strings valem para todas as contas da aplicação. Não existe credencial por banco.

## 6. Ativar o conector "MeuPluggy" na aplicação

O passo mais pulado, e sem ele nada funciona. No Dashboard, abra a aplicação e crie uma
conexão. Vai abrir um seletor de conectores:

- **Não escolha o seu banco.** Nubank, Itaú, Inter e os outros aparecem na lista, mas não
  valem aqui — os bancos você já conectou no passo 2, dentro do Meu Pluggy.
- **Não escolha Sandbox nem Pluggy Bank.** Costumam aparecer primeiro e são só teste, com
  dados fictícios.
- **Escolha o conector "MeuPluggy".** Faça login com a conta do Meu Pluggy e autorize.

Se "MeuPluggy" não aparece no seletor, ele precisa ser habilitado uma vez: configurações de
conectores da aplicação → ative MeuPluggy → volte ao seletor.

Conectou um banco novo depois? Repita este passo para ele. Toda conta nova no Meu Pluggy
precisa ser vinculada à aplicação para aparecer no projeto.

Deu certo se: a conexão aparece na aplicação e sai do estado de espera.

## 7. Levar isso para o pluggy-mcp

Específico deste repositório, não da Pluggy.

Credenciais nunca vão no `config.yml`. No `.env` na raiz do repositório:

```
PLUGGY_CLIENT_ID=...
PLUGGY_CLIENT_SECRET=...
```

Os item ids vão em `config/config.yml` (`cp config/config.example.yml
config/config.yml`). Copie cada proxy `itemId` do Dashboard em **Applications → sua
aplicação → Connected Items**. Pluggy emite um item por *banco*, não por conta.

**Guarde esses ids. Isto é a parte mais importante da página.**

`GET /v2/items` **não** responde `403 LIST_ITEMS_FEATURE_NOT_ENABLED`, como uma versão
anterior deste arquivo afirmava. Medido em conta pessoal, duas vezes: ele responde

```
200 {"results": [], "next": null}
```

— uma lista **vazia e bem-sucedida**, no mesmo momento em que `GET /items/{id}` devolve
`200 UPDATED` para cada item, com as mesmas credenciais, na mesma aplicação.

Ou seja: **a descoberta automática não vê nada e não tem como saber que não está vendo nada.**
Uma lista vazia é indistinguível de "esta aplicação realmente não tem conexões".

Consequência prática: um banco conectado depois fica invisível, sem aviso nenhum. O
`config.yml` não é conveniência, é o único registro confiável de quais itens existem.

Prefira o `.env` ao `export`: um servidor stdio herda o ambiente do cliente MCP que o
lançou, não do seu shell.

## Sintoma → passo que faltou

| Sintoma | Causa |
|---|---|
| `GET /v2/items` devolve lista vazia | **Duas causas, indistinguíveis pela API.** Ver abaixo — não conclua nada só com isso |
| Conta não aparece no Meu Pluggy | Passo 2: autorização no banco não foi concluída |
| Banco novo não aparece no projeto | Passo 6 de novo, para a conta nova |
| Client Secret vazio ou estranho | Passo 5: abra a aba Aplicação |
| Dados só de teste, valores fictícios | Passo 6: escolheu Sandbox ou Pluggy Bank |
| `404` nos item ids | `config.yml` ainda com os ids de exemplo |
| Dados de ontem, não de hoje | Nada faltou: Meu Pluggy sincroniza a cada ~24h e um item proxy não pode ser atualizado pela API |
| Somando cartão, total sai errado | Nada faltou: a Pluggy inverte o sinal de `amount` no cartão. Compra é **positiva** no cartão e negativa na conta corrente |

## Lista vazia: as duas causas

Uma lista vazia em `GET /v2/items` tem duas explicações, e **a API não as separa**:

1. **Passo 6 não foi feito** — o conector MeuPluggy não foi ativado ou nenhuma conexão foi
   criada a partir dele. Aqui não existe item nenhum.
2. **A listagem de itens não está habilitada para a sua equipe** — os itens existem e
   funcionam, mas não aparecem na listagem. É o caso desta conta.

**O teste que separa as duas**, e o único que decide: pegue um `itemId` no Dashboard em
**Applications → sua aplicação → Connected Items** e leia esse item direto.

- Respondeu `200` com um `status` → causa 2. O item existe. Coloque o id no `config.yml` e
  pare de procurar erro na configuração do Pluggy.
- Respondeu `404` → causa 1. Volte ao passo 6.

Não inverta a ordem disso. Concluir "o conector não está ativado" a partir da lista vazia
manda você refazer uma configuração que já estava correta — foi exatamente o que aconteceu
aqui antes de alguém rodar o teste.
