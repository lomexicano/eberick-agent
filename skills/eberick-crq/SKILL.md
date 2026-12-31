---
name: eberick-crq
description: Gera arquivos .crq válidos e importáveis no AltoQi Eberick (pilares, fundações, nós, vigas com paredes/aberturas/cargas extras, barras de bordo livre, lajes maciças/treliçadas/pré-moldadas/em balanço, cargas livres, muros e protensão) sem precisar de nenhum arquivo externo de referência.
---

# Roteiro Autocontido para Agentes de IA — Geração de Arquivos `.crq` (AltoQi Eberick)

> **Leia isto primeiro (para qualquer modelo de IA):**
> Este é um **arquivo único e 100% autocontido** com todas as regras, exemplos e código Python necessários para gerar arquivos `.crq` válidos e importáveis no **AltoQi Eberick** (testado no Eberick 2026, formato `19.000000`, `pt-BR`), **sem precisar de nenhum outro arquivo de referência**.

---

## REGRA DE OURO #0 — COMO GERAR UM `.crq` SEM ERRAR

1. **NUNCA escreva um arquivo `.crq` manualmente linha por linha no texto da resposta.**
   Mesmo sem a tabela de layers, um croqui real tem milhares de linhas de entidades e exige IDs únicos, floats com 6 casas decimais, polígonos fechados e quebras de linha `CRLF`.
2. **SEMPRE escreva e execute um script Python** (adaptando o template pronto da **Seção 4**) que:
   - **Passo A:** Emite diretamente o **cabeçalho mínimo validado de 77 linhas** (`HEADER` + `TABLES` com `0` layers + `DIMENSION CONFIG`) — o Eberick mescla automaticamente os layers do projeto aberto na importação!
   - **Passo B:** Monta os elementos estruturais a partir de listas limpas (pilares, nós, vigas, lajes, cargas, etc.) atribuindo IDs sequenciais automaticamente (`1, 2, 3, ...`).
   - **Passo C:** Executa **validações automáticas (`assert`)** antes de salvar (`b <= h` em pilares, IDs únicos, aberturas menores que a parede, engastes em lajes em balanço).
   - **Passo D:** Grava o arquivo com `encoding='latin-1'` (`Windows-1252`) e quebra de linha `CRLF` (`\r\n`).
   - **Passo E:** (Recomendado) Gera uma imagem `.png` simples em `matplotlib` mostrando pilares, vigas, nomes e lajes em planta para conferência visual antes de entregar ao engenheiro.

---

## 0. Cabeçalho Mínimo Validado (77 Linhas — Sem Layers!)

Todo arquivo `.crq` começa com este bloco fixo exato (validado na importação direta no Eberick sem nenhuma definição de layer e sem sufixo de versão no nome do software):

```text
CRQ
0
SECTION
2
HEADER
10
AltoQi Eberick
16
3
11
19.000000
12
313
19
0
17
0
18
pt-BR
13

14
1
7
ENDSEC
0
SECTION
2
TABLES
0
TABLE
2
LAYER
411
0
8
0
7
ENDTAB
0
TABLE
2
TRELIÇAS
207
0
8
0
7
ENDTAB
7
ENDSEC
0
TABLE
2
DIMENSION CONFIG
8
9
1350
0.200000
1351
0.100000
1352
0.100000
1353
0
1354
0.100000
1357
1
1358
0
1355
1
1356
0.100000
7
ENDTAB
```

Logo em seguida vêm, **nesta ordem obrigatória**, as seções de dados (todas delimitadas por `0 / SECTION / 2 / <NOME>` ... `7 / ENDSEC`) e o encerramento `7 / EOF`:
1. `ENTITIES` (começa com `8 / <contador>`) — pilares, fundações, nós, trechos, barras, lajes, cargas livres, paredes estruturais, muros e cabos de protensão.
2. `DADOS_BASE` — GUID (`4505`), layer padrão (`26 = 0`), escala (`22 = 0.020000` = `1:50`), flags fixas (`23=5`, `27=1020`, `24=0`, `25=1`).
3. `VIGAS` (começa com `8 / <qtd vigas>`) — agrupa `ElementoTrecho` em `ElementoViga` nomeadas.
4. `PAREDES` (começa com `8 / <qtd paredes estrut.>`) — agrupa `ElementoParedeEstrut` em `TElementoParede` (vazia `8 / 0` se não houver paredes estruturais).
5. `FUNDACOESASSOCIADAS` — blocos `0 / TFundacoesAssociadas` (vazia se não houver fundações associadas).
6. `PAREDESALVENARIA` (começa com `8 / 0`) — módulo de alvenaria estrutural.
7. `7 / EOF`.

*(Atenção ao ler/parsear um `.crq` existente: **NUNCA** separe entidades quebrando em qualquer `tag == 0`! Existem blocos aninhados internos: `5050..5050` Consolos, `5133/5134..END` Extremidades, `520 / Parede ... 7 / END Parede` contendo `0 / ElementoParede`, e `8 / POLIGONOCABOPROTENSAO ... 7 / ENDPOLIGONOCABOPROTENSAO` contendo `0 / Poligonal`.)*

---

## 1. Fluxo de Trabalho Passo a Passo (Para o Agente Seguir na Ordem)

```text
[1] Ler entradas (planta DXF/PDF/imagem, níveis, pé-direito, cargas NBR 6120, origem (0,0))
       │
       ▼
[2] Converter coordenadas para CENTÍMETROS (cm) na origem do projeto no Eberick
       │   (Ex.: se o DXF está em metros, multiplique tudo por 100!)
       ▼
[3] Definir Pilares (P1..Pn) — garantir continuidade vertical e fora de portas/janelas
       │   CHECK OBRIGATÓRIO: b <= h SEMPRE! (Se horizontal, rotacione 90°: 612 = 1.570796)
       ▼
[4] Definir Nós (ElementoNo) — encontros viga-viga, balanços e transições com/sem parede
       │
       ▼
[5] Definir Vigas (ElementoTrecho + ElementoViga) — sugestão prática: múltiplos de 10 cm (30, 40, 50, 60)
       │   Calcular offsets (644..647) do centro do apoio até a face do pilar
       │   Embutir paredes (520/Parede) + aberturas (520/Abertura) + cargas extras (762/763)
       ▼
[6] Definir Lajes (ElementoLajeContornoComPilar) + Barras de bordo livre (ElementoBarra)
       │   Contorno fechado em sentido anti-horário + semente (556/557) no interior da laje
       ▼
[7] (Opcional) Adicionar Fundações associadas, Cargas livres sobre lajes, Paredes estruturais,
    Muros ou Cabos de protensão
       │
       ▼
[8] Rodar validações automáticas + gerar planta de conferência PNG + entregar o .crq
```

---

## 2. Regras Obrigatórias & Erros Clássicos (`❌ ERRADO` vs `✅ CERTO`)

### 2.1 Encoding, Assinatura e Quebra de Linha
- **Linha 1:** exatamente `CRQ`
- **Linha 2 em diante:** pares estritos `tag` (uma linha) + `valor` (linha seguinte).
- **Encoding:** `latin-1` (`Windows-1252`).
- **Quebra de linha:** `CRLF` (`\r\n`).
- **Sentinela "não definido" (usada em `5400`, `685`, `686`):** `337000003727550702683655951914398384128.000000`

### 2.2 Erro L24 em Pilares Retangulares (`b <= h` SEMPRE!)
O Eberick rejeita com **`Erro L24 - seção inconsistente`** qualquer pilar retangular com `b > h`.

- **`❌ ERRADO`** (pilar deitado `30 cm` em X × `15 cm` em Y):
  ```text
  620 = 30.000000   # ERRO! b > h gera Erro L24!
  622 = 30.000000
  625 = 15.000000
  612 = 0.000000
  ```
- **`✅ CERTO`** (manter `b = 15 <= h = 30` e rotacionar `90°` = `1.570796 rad`):
  ```text
  620 = 15.000000   # b (menor dimensão)
  622 = 15.000000   # espelho de b
  625 = 30.000000   # h (maior dimensão)
  612 = 1.570796    # 90° em radianos -> ocupa 30 cm em X e 15 cm em Y!
  ```
- **Pilares em L (`626 = 4`):** exigir `b1 >= 12 cm`, `h1 >= 12 cm`, `b >= b1 + 5 cm` e `h >= h1 + 5 cm`.
- **Ponto fixo (`613`):** ao gerar do zero, use **sempre `613 = 0` (centro)** — assim `(100, 101)` é diretamente o centro geométrico `(Xc, Yc)` do pilar!
- **Verticalidade de pilares (`527`):** quando o centro de um pilar se desloca em planta entre pavimentos (ex.: redução de seção `80×20` no pavimento abaixo → `50×20` acima, deslocando o CG em 15–30 cm), defina explicitamente a tag `527` em `ElementoPilar` (ou altere via `eberick-cli inclined pillar-verticality`):
  - `527 = 0` → **`Automático`** (padrão; o Eberick decide pela sobreposição das seções).
  - `527 = 1` → **`Inclinado`** (pilar realmente inclinado entre pavimentos; pode ser alinhado em múltiplos andares com `alincl`).
  - `527 = 2` → **`Vertical`** (redução/mudança de seção mantendo a barra vertical no pórtico — evita que o Eberick modele um pilar inclinado indevidamente!).

### 2.2.1 Pilares e Fundações como "Nós Grandes" vs Eixo das Vigas (REGRA CRÍTICA!)
No Eberick, **pilares e fundações funcionam como "nós grandes"** (toda a área da seção transversal em planta é região de apoio válida), enquanto **vigas são barras definidas exclusivamente pelo seu eixo central**.

- **Regra fundamental:** o Eberick só considera uma viga apoiada em um pilar/fundação se o **eixo da viga** cair **dentro ou sobre a face/quina** da seção do pilar.
- **❌ ERRADO (quase-apoio fora da face → mini-trecho de alto cisalhamento):**
  ```text
  P7 (15x30)           P8 (15x30)
  ┌───┐                │ V7 │
  │ • │                │  o─┼────── V9 (eixo 2 cm ACIMA da face de P8!)
  └───┼────── V8       ┌──┴─┐         -> V9 apoia em V7, criando um mini-trecho
  │ V7│  (✅ OK: eixo  │ •  │            de 2 cm em V7 com cisalhamento extremo!
  │   │   na quina!)   └────┘
  ```
- **✅ CERTO:** ajuste o eixo da viga (ou a seção/posição do pilar) para que o eixo incida sobre a seção ou quina do pilar (como `V8` na quina de `P7`), eliminando qualquer mini-trecho de apoio na viga transversal.
- **Alinhamento pela face externa ("sem dentes aparentes"):** em fachadas e paredes de divisa, **nunca** centralize um pilar `19×40` (perpendicular à parede) no eixo da viga se isso fizer o pilar projetar-se para fora da fachada ("dente"). Como as vigas não precisam passar pelo centro do pilar — basta que o eixo caia em qualquer ponto dentro da seção do pilar — **alinhe a face externa do pilar rente à face externa da viga/parede** (deslocando o CG do pilar para dentro da edificação e ajustando os offsets `644..647` da viga!).
- **Orientação da maior inércia:** sempre que compatível com a arquitetura, oriente a **maior dimensão (`h`)** de pilares retangulares **no sentido do maior vão das vigas** que nele se apoiam (maior rigidez à flexão e menor deslocamento/armadura), embutindo o pilar na parede correspondente.
- **Validação automática:** após gerar o `.crq` (ou no croqui aberto), execute `eberick-cli crq check-supports <arquivo.crq>` (offline) ou `eberick-cli cad check-supports --floor "<pav>"` (online) para detectar qualquer quase-apoio fora da face ou trecho curto `<= 35 cm`.

### 2.2.2 Cargas Típicas (NBR 6120:2019) e Contagem de `ENTITIES` (REGRA CRÍTICA!)
- **Contagem `ENTITIES` (`tag 8`):** o total declarado logo após `SECTION / ENTITIES` **DEVE incluir** cada `ElementoParede` embutido dentro dos `ElementoTrecho` (pois `ElementoParede` começa com `0\nElementoParede` e consome um ID `3`). Declarar a contagem sem os `ElementoParede` faz o parser do Eberick dessincronizar e travar na importação!
- **Cargas Típicas no `.crq` (`4914 = 1`):** o formato `.crq` **preserva integralmente** o vínculo com os grupos de `Sistema -> Cargas típicas` (evitando subdimensionamento de revestimentos):
  - **Em `ElementoLajeContornoComPilar`:** `4914 = 1`, `5150 = <Nome exato do grupo>` (ex.: `008 - Residencial - Dormitórios`, `012 - Residencial - Sala`, `014 - Residencial - Sanitários`, `040 - Balcões, sacadas, varandas e terraços - Residencial`, `021 - Coberturas - Com acesso para manutenção ou inspeção`), `5151 = Acidental (kgf/cm²)`, seguidos dos pares `(esp_cm, gamma_kgf_cm3)` de Pavimento (`5152/5153`), Contra-piso (`5154/5155`), Impermeabilização (`5156/5157`), Regularização (`5158/5159`), Reboco (`5160/5161`) e Forro suspenso (`5162/5163`).
  - **Em `ElementoParede`:** `4914 = 1`, `5150 = <Nome exato do grupo>` (ex.: `08 - Bl. vedação cerâmico vazado 18cm (14 + 2x2)`), `5151 = carga total (kgf/cm²)`, `5178 = 1` (obter dos revestimentos), seguidos dos pares `(esp_cm, gamma_kgf_cm3)` de Rev01 (`5168/5169`), Rev02 (`5170/5171`), Rev03 (`5172/5173`), Rev04 (`5174/5175`) e Enchimento (`5176/5177`).
  - Para alterar em lote no croqui aberto, use `eberick-cli cad typical-load apply --floor "<pav>" --type laje|viga --group "<grupo>" --targets "L202,L203,..." --apply` (edita 1 elemento + replica com `cpdados`).

### 2.3 Alturas de Vigas (`625`), Pré-dimensionamento e Engaste de Lajes em Balanço
- **Evite uniformizar alturas de vigas em excesso:** faça pré-dimensionamento trecho a trecho (ou por vão dominante). No baldrame (sem lajes), vãos curtos (`<= 3,5 m`) costumam trabalhar bem com `h = 30 cm`, reservando `40–50 cm` para vãos longos ou tirantes. Nos pavimentos superiores, divida a viga (ou varie a altura por trecho com `663 = 0`) quando houver mudança significativa de vão (ex.: `30–40 cm` em vãos curtos de `2–3,5 m` vs `50–65 cm` apenas nos grandes vãos de `5–6+ m`).
- **Alturas de vigas (sugestão prática, não obrigatória):** quando compatível com o projeto, costuma ser conveniente adotar múltiplos de `10 cm` (`30, 40, 50, 60 cm`) pela compatibilidade com tábuas comerciais de forma (`20, 30, 40 cm`), mas alturas intermediárias (`35, 45 cm`, etc.) são perfeitamente válidas quando necessárias.
- **Lajes em balanço (REGRA ESSENCIAL):** toda laje em balanço (com bordos livres `ElementoBarra`) **deve** ser engastada:
  - Na **viga de contorno** (`671 = 3`), **OU**
  - Na **laje adjacente do pavimento interno** (`671 = 2` marcado em **ambas** as lajes no trecho compartilhado), **desde que a laje interna seja estruturalmente compatível com o engaste** (ex.: em laje maciça ou laje unidirecional com vigotas contínuas na direção do balanço — **nunca** tente engastar em uma laje unidirecional cujas vigotas estejam no sentido transversal/perpendicular ao balanço!).

### 2.4 Tabela de Conversão de Unidades (NUNCA CONFUNDA!)

| O que você tem na cabeça / UI | Unidade no `.crq` | Fórmula | Exemplo pronto |
|---|---|---|---|
| Coordenadas e dimensões (`cm`) | `cm` | `× 1` | `3,50 m` → `350.000000` |
| Ângulo (`graus`, anti-horário) | `radianos` | `graus × π / 180` | `90°` → `1.570796`; `45°` → `0.785398`; `30°` → `0.523599` |
| Carga linear extra em viga (`763`) | **`kgf/cm`** | `kgf/m ÷ 100` | `600 kgf/m` → `6.000000` |
| Carga de área em laje (`674`, `675`, `TElementoCargaArea.763`) | **`kgf/cm²`** | `kgf/m² ÷ 10000` | `200 kgf/m²` → `0.020000`; `50 kgf/m²` → `0.005000` |
| Peso específico de parede (`702`) | **`kgf/cm³`** | `kgf/m³ ÷ 1000000` | `1292 kgf/m³` → `0.001292` |
| Força por cordoalha de protensão (`6155`) | **`kgf`** | `tf × 1000` | `15 tf` → `15000.000000` |
| Vértices da `Poligonal` do cabo (`100..103`) | **unidades de papel** | `cm × DADOS_BASE.22` | Na escala `1:50` (`0.02`): `100 cm` → `2.000000` |

**Exemplo resolvido de carga de alvenaria (NBR 6120:2019):**
- Bloco cerâmico vazado `14 cm` (`1,1 kN/m²`) + `2 cm` reboco em cada face (`0,04 m × 19 kN/m³ = 0,76 ≈ 0,8 kN/m²`) = **`1,9 kN/m²`**.
- Convertendo para `kgf/m²`: `1,9 × 1000 / 9,80665 = 193,75 kgf/m²`.
- Para parede de espessura `15 cm` (`0,15 m`): peso específico equivalente = `193,75 / 0,15 = 1291,6 kgf/m³` → **`702 = 0.001292`**.
- Com pé-direito `300 cm` e viga superior de `30 cm` (`h_parede = 270 cm`): carga linear = `193,75 × 2,70 = 523,1 kgf/m`.
  *(Conferência: `700 × 701 × 702 × 100 = 270 × 15 × 0.001292 × 100 = 523,26 kgf/m` ✅)*

### 2.5 Como Calcular os Offsets `644, 645, 646, 647` de uma Viga (PASSO A PASSO!)
Este é o erro mais comum em modelos menos experientes. Leia com atenção:

Cada `ElementoTrecho` liga um apoio inicial `521` (em `(X1, Y1)`) a um apoio final `522` (em `(X2, Y2)`):
- **`644, 645`** = `(ΔX1, ΔY1)` **em coordenadas globais (`cm`)** indo do ponto `(100, 101)` do apoio `521` até a **face onde o trecho da viga começa**.
- **`646, 647`** = `(ΔX2, ΔY2)` **em coordenadas globais (`cm`)** indo do ponto `(100, 101)` do apoio `522` até a **face onde o trecho da viga termina**.
- Se o apoio for um **`ElementoNo`**, o offset naquele extremo é **`(0.0, 0.0)`**!

**Exemplo numérico 1 — Viga horizontal centralizada ligando `P1 (0, 0)` a `P2 (300, 0)`:**
- Suponha `P1` e `P2` com largura física em planta `wx = 20 cm` (`X` vai de `-10` a `+10` em `P1`, e de `290` a `310` em `P2`).
- A viga sai da face direita de `P1` (`X = +10`) até a face esquerda de `P2` (`X = 290`):
  - `644 = +10.000000`, `645 = 0.000000` (desloca `+wx1/2` em X a partir de `P1`)
  - `646 = -10.000000`, `647 = 0.000000` (desloca `-wx2/2` em X a partir de `P2`)

**Exemplo numérico 2 — Mesma viga horizontal, porém alinhada pela face SUPERIOR de pilares `20×40` (`hy = 40 cm`), com viga de largura `bw = 15 cm`:**
- Face superior dos pilares está em `Y = +20`. O eixo da viga (`bw = 15`) fica a `7,5 cm` abaixo da face superior → `Y_eixo = +20 - 7,5 = +12,5 cm`:
  - `644 = +10.000000`, `645 = +12.500000`
  - `646 = -10.000000`, `647 = +12.500000`
  - `655 = 2` (alinhada pela face superior/direita)

**Exemplo numérico 3 — Viga vertical descendo de `P1 (0, 0)` para `P3 (0, -300)` (pilares com altura física em planta `hy = 30 cm`):**
- A viga sai da face inferior de `P1` (`Y = -15`) até a face superior de `P3` (`Y = -285`):
  - `644 = 0.000000`, `645 = -15.000000`
  - `646 = 0.000000`, `647 = +15.000000`

### 2.6 Nomenclatura Padrão Recomendada
- **Pilares:** `P1, P2, P3, ...` (mesmo nome na prumada em todos os pavimentos, cima → baixo, esquerda → direita).
- **Vigas:** Baldrame = `VB1, VB2, ...`; Laje 1 = `V201, V202, ...`; Laje 2 = `V301, ...`; Cobertura = `V401, ...`.
- **Lajes:** Laje 1 = `L201, L202, ...`; Laje 2 = `L301, ...`.
- **Escadas:** sentido descendente `LE1` (lance superior), `LE2` (patamar), `LE3` (lance inferior).

### 2.7 O que o `.crq` NÃO Suporta (Limitações Oficiais do Eberick)
- **Elementos inclinados entre pavimentos (lances de escada `LE1`/`LE3`, rampas, vigas/pilares inclinados entre níveis):** são excluídos na importação/exportação `.crq`.
- **Solução padrão:** deixe o vão da escada aberto (sem laje) no `.crq` e oriente o engenheiro a lançar os lances inclinados no Eberick. *(Observação: um nível intermediário isolado PODE ter seu próprio `.crq` com os pilares, viga de apoio, 4 nós, 5 `ElementoBarra` e a laje do patamar `LE2` com `524 = E1`.)*

---

## 3. Catálogo de Exemplos Prontos de Cada Entidade `.crq`

Abaixo estão exemplos **exatos, linha por linha**, de todas as entidades principais. Copie a estrutura e substitua apenas os valores comentados.

### 3.1 `ElementoPilar` (Retangular Vertical, Horizontal 90°, Seção L e Capitel)

**Valores de enums principais:**
- **Seção (`626`):** `0`=Retangular, `1`=T, `2`=I, `4`=L, `6`=Ret. Vazada, `7`=U, `8`=`+` (Cruz), `9`=Circular (`b=0` maciça), `10`=L aberto (`607`=ângulo abertura em rad).
- **Vínculo (`619`):** `0`=Rotulado, `1`=Engastado, `2`=Apenas MB, `3`=Apenas MH.
- **Verticalidade (`527`):** `0`=Automático, `1`=Inclinado, `2`=Vertical.
- **Ambiente (`627`):** `0`=Externo, `1`=Interno, `2`=Contato com solo.
- **Ponto fixo (`613`):** `0`=Centro *(use sempre `0` ao gerar!)*, `1`=Inf-Esq, `2`=Inf-Meio, `3`=Inf-Dir, `4`=Dir-Meio, `5`=Sup-Dir, `6`=Sup-Meio, `7`=Sup-Esq, `8`=Esq-Meio.

```text
0
ElementoPilar
3
1                          <-- ID único
240
CR-Pilares
246
CR-Textos dos elementos
100
0.000000                   <-- X do centro (cm)
101
0.000000                   <-- Y do centro (cm)
5050
class TConjuntoElemConsolo
  ... (4 blocos 5051..5051 com 5060 = 1, 2, 3, 4; veja o script Python da Seção 4) ...
5050
END
610
P1                         <-- Nome do pilar
626
0                          <-- 0=Retangular (4=L, 1=T, 2=I, 6=RVaz, 7=U, 8=+, 9=Circ, 10=L aberto)
620
15.000000                  <-- b (SEMPRE <= h!)
621
0.000000                   <-- h1 (só em L/T/I/U/+/RVaz)
622
15.000000                  <-- espelho de b
623
0.000000                   <-- espelho de h1
624
0.000000                   <-- b1 (só em L/T/I/U/+/RVaz)
625
30.000000                  <-- h
607
1.570796                   <-- abertura 90° (ou ex. 2.094395 para 120° em L aberto)
612
1.570796                   <-- rotação: 0.000000 (vertical) ou 1.570796 (90° = horizontal!)
619
1                          <-- 1=Engastado (0=Rotulado, 2=Apenas MB, 3=Apenas MH)
527
0                          <-- 0=Automático (1=Inclinado, 2=Vertical)
613
0                          <-- 0=Centro
6800
5
104
0.052950
105
0.052950
614
0
615
0
617
0.000000                   <-- Elevação (cm)
618
0
627
0                          <-- Ambiente: 0=Externo, 1=Interno, 2=Contato com solo
777
0
781
0
770
0                          <-- Capitel: 0=Não; se 1, adicionar 771(b), 772(h), 773(esp), 774(rot rad), 778(0), 779(0), 780(0)
782
1                          <-- Manter seção constante na prumada (1=Sim)
261
0.211800
250
Arial
251
0
775
1
```

---

### 3.2 `ElPilarFundacao` (Pilar de Fundação, Sapata, Tubulão, Bloco e Associadas)

Usa **exatamente** o cabeçalho do `ElementoPilar` acima (trocando `0 / ElementoPilar` por `0 / ElPilarFundacao` e `627 = 2` Contato com solo) e acrescenta o bloco de fundação logo após `775 / 1`:

**Resumo rápido de qual combinação usar:**
- **Pilar de Fundação — Bloco (padrão em baldrames):** `630=0`, `637=0`, `634=0`, `5183=0`, `5280=0`, `5290=0`.
- **Pilar de Fundação — Tubulão:** `630=0`, **`637=1`**, `631=200.0`, `5183=0`.
- **Pilar de Fundação — Sapata comum:** `630=1`, `634=0`, `5183=0`.
- **Pilar de Fundação — Sapata de Divisa:** `630=1`, **`634=1`**, `5183=0`.
- **Fundação Direta — Sapata explícita:** `630=1`, `5183=2`, **`5290=1`** + sub-bloco: `5291` (`Lado B`), `5292` (`Lado H`), `5293` (`H1`), `5294` (`1`=com colarinho / `0`=sem colarinho), `5295` (`H0` ou `H1` se sem colarinho), `5296` (`LB Colarinho` ou `Lado B`), `5297` (`LH Colarinho` ou `Lado H`), `5298/5299` (excentricidades B/H), `5288` (`0`=auto), `5289` (posição 3×3: `0`=Sup-Esq, `4`=Centro).
- **Fundação Direta — Bloco explícito:** `630=0`, `5183=2`, **`5280=1`** + sub-bloco: `5281` (`Esp. B` cm), `5282` (`Esp. H` cm), `5283` (`hb` cm), com `638=1` (1 estaca) ou `2` (2 estacas).
- **Estaca Isolada:** `630=2`, `5183=0`, `626=9`, `620=0`, `625=25.0` (e vínculo apoio `633`: `0`=Rotulado, `1`=Engastado, `3`=Elástico/Discretizado com molas `750/751=2` e `756/757=5000.0`).
- **Fundação Associada (ligando IDs `6` e `7`):** em `SECTION / FUNDACOESASSOCIADAS`:
  ```text
  0
  TFundacoesAssociadas
  5001
  6
  5001
  7
  ```
  *(Nos `ElPilarFundacao` associados: `630=1`, `5183=2`, e na fundação principal `5284..5287` guardam as pré-dimensões da sapata associada.)*

---

### 3.3 `ElementoNo` (Apoio Viga-Viga, Balanço ou Divisor de Parede)

```text
0
ElementoNo
3
10                         <-- ID único
240
CR-Vigas
100
212.500000                 <-- X global (cm)
101
-419.990000                <-- Y global (cm)
5050
class TConjuntoElemConsolo
  ... (2 blocos 5051 com 5060 = 2 e 4, 5061 = 1) ...
5050
END
```

---

### 3.4 `ElementoTrecho` (com Parede + Abertura + Múltiplas Cargas Extras + Vínculos) e `ElementoViga`

**Enums essenciais de vigas:**
- **Vínculo de extremidade (`641` início `521`, `642` fim `522`):** `0`=Rotulado, `1`=Semirrígido, `2`=Engastado (padrão).
- **Redução na rigidez (`805` início, `806` fim):** fração decimal (`0.00`=0% engastado rígido, `0.25`=25% padrão em pilar, `0.50`=50% semirrígido customizado, `1.00`=100% rotulado).
- **Seção da viga (`626`):** `0`=Retangular, `1`=Seção T (`620=bf, 621=hf`), `2`=Seção L (`620=bf, 621=hf`).
- **Grupos de carga extra (`762` + `763` em `kgf/cm`, repetível!):** `G2`=Adicional (permanente), `S`=Solo, `Q`=Acidental, `A`=Água, `AS`=Subpressão.
- **Viga invertida:** `652 = h - h_laje` (ex.: `30.000000` para viga `h=40` e laje `h=10`).
- **Ambiente da viga (`ElementoViga.662`):** `0`=Externo, `1`=Interno, `2`=Contato com solo.

```text
0
ElementoTrecho
3
20                         <-- ID do trecho
240
CR-Vigas
246
CR-Textos dos elementos
100
0.000000
101
0.000000
762                        <-- OPCIONAL (repetível!): carga extra linear
Q                          <-- Grupo: G2 (Adic), S (Solo), Q (Acid), A (Água), AS (Subpressão)
763
6.000000                   <-- 600 kgf/m ÷ 100 = 6.000000 kgf/cm
521
1                          <-- ID do apoio inicial (P1)
522
2                          <-- ID do apoio final (P2)
640
0
641
2                          <-- Vínculo início: 2=Engastado, 1=Semirrígido, 0=Rotulado
642
2                          <-- Vínculo fim:    2=Engastado, 1=Semirrígido, 0=Rotulado
520                        <-- OPCIONAL: parede de alvenaria embutida no trecho
Parede
0
ElementoParede
3
21                         <-- ID único da parede (compartilha sequência de ENTITIES!)
240
CR-Vigas
100
10.000000                  <-- X início real da parede (face de P1)
101
0.000000                   <-- Y início real da parede
102
290.000000                 <-- X fim real da parede (face de P2)
103
0.000000                   <-- Y fim real da parede
700
270.000000                 <-- Altura da parede (cm)
701
15.000000                  <-- Espessura da parede (cm)
702
0.001292                   <-- Peso específico (kgf/cm³) -> 1292 kgf/m³
260
4
261
0.211800
250
Arial
251
0
4914
0
520                        <-- OPCIONAL (repetível!): abertura de porta/janela na parede
Abertura
690
120.000000                 <-- Largura da abertura (cm)
691
120.000000                 <-- Altura da abertura (cm)
520
End Abertura
7
END Parede
643
0.000000
644
10.000000                  <-- ΔX1 (face de P1)
645
0.000000                   <-- ΔY1
646
-10.000000                 <-- ΔX2 (face de P2)
647
0.000000                   <-- ΔY2
5470
0
626
0                          <-- 0=Retangular, 1=T, 2=L
620
0.000000                   <-- bf (em T/L)
621
0.000000                   <-- hf (em T/L)
622
0.000000
623
0.000000
624
15.000000                  <-- Largura bw (cm)
625
40.000000                  <-- Altura h (cm — múltiplo de 10!)
607
1.570796
655
0                          <-- Alinhamento: 0=Eixo, 1=Face inf/esq, 2=Face sup/dir
652
0.000000                   <-- Elevação (cm; positivo para viga invertida)
653
0.000000
654
0
656
0
805
0.250000                   <-- Redução rigidez início (0.25 pilar, 0.0 nó, 1.0 rótula)
806
0.250000                   <-- Redução rigidez fim
807
0
808
0
5133
class TExtremidadeTrecho
5130
0
5131
0.000000
5132
1
5133
END
5134
class TExtremidadeTrecho
5130
0
5131
0.000000
5132
1
5134
END
261
0.211800
250
Arial
251
0
816
0
817
1
818
0.003000
819
0.150000
824
0.000000
825
0.000000
6060
0.000000
6062
1
```

E em **`SECTION / VIGAS`**, agrupe os trechos pertencentes à mesma viga contínua:
```text
0
ElementoViga
660
V201                       <-- Nome da viga
661
0
662
0                          <-- Ambiente: 0=Externo, 1=Interno, 2=Contato com solo
663
1                          <-- Manter seção constante (1=Sim)
5401
0
842
1
6301
-1                         <-- Protensão: -1=Sem protensão; 1=Viga protendida (+ 6202=1, 6203=3, 6204=20.0)
658
0
649
0
657
30.000000
5400
337000003727550702683655951914398384128.000000
523
20                         <-- ID de cada ElementoTrecho (repetir em ordem sequencial se viga contínua!)
6570
0
```

---

### 3.5 `ElementoBarra` (Bordo Livre de Laje — Espessura 0)

Use para fechar contorno de lajes sem viga (ex.: patamar em balanço ou bordo paralelo às vigotas). **NÃO** vai para `SECTION / VIGAS`.
```text
0
ElementoBarra
3
27
240
CR-Vigas
100
0.000000
101
0.000000
521
2                          <-- ID do apoio inicial
522
26                         <-- ID do apoio final (ElementoNo ou Pilar)
640
0
641
2
642
2
643
0.000000
644
7.500000                   <-- ΔX1 global até a face inicial
645
-25.000000                 <-- ΔY1 global
646
0.000000                   <-- ΔX2 global até a face final
647
0.000000                   <-- ΔY2 global
5470
0
```

---

### 3.6 `ElementoLajeContornoComPilar` (Lajes e Vínculos de Bordo)

**Enums essenciais de lajes:**
- **Vínculo de cada aresta (`671`, logo após cada `523`):**
  - `0` = **Bordo livre** (sobre `ElementoBarra`)
  - `1` = **Apoiado** em viga
  - `2` = **Engastado entre lajes adjacentes** *(IMPORTANTE: gravar `671 = 2` em **AMBAS** as lajes vizinhas no trecho compartilhado!)*
  - `3` = **Engastado na viga / em balanço** (ex.: patamar de escada `LE2` engastado em `V221`)
- **Tipo de laje (`673`):** `1`=Nervurada, `2`=Pré-moldada, `3`=Maciça, `4`=Treliçada 1D, `5`=Treliçada 2D, `10`=Vigota protendida.
  *(Para lajes não-maciças, incluir catálogo de enchimento após `4908`: `4910` = tipo ex. `Treliçada 1D`/`Treliçada 2D`/`Pré-moldada`/`Nervurada`, `4911` = enchimento ex. `EPS Unidirecional`/`EPS Bidirecional`/`Tijolo cerâmico`, `4912` = dimensão ex. `B8/30/125`, `B8/40/40`, `B10/15/19`; espessura total `h = ec (677) + ee (678)`.)*
- **Patamar de escada:** laje maciça comum com tag opcional **`524 = <nome da escada>`** (ex.: `524 = E1`) logo após `670` (ex.: `670 = LE2`).
- **Ambiente (`667`):** `0`=Externo, `1`=Interno, `8`=Contato com solo.
- **Cargas:** `674` = Acidental (`kgf/cm²`, ex. `150 kgf/m² = 0.015000`); `675` = Revestimento (`kgf/cm²`, ex. `100 kgf/m² = 0.010000`).
- **Elevação / rebaixo (`687`):** `0.0` normal; `-15.0` para rebaixo de 15 cm.
- **Polígonos `560..566`:** 4 polígonos fechados (`primeiro vértice == último vértice`), sendo `560` face interna, `562` eixo, `564` face externa, `566` contorno auxiliar — e a semente **`556 / 557`** (ponto interior da laje) DEVE estar estritamente dentro do polígono! *(O Eberick refina os recortes de pilares automaticamente na importação.)*
- **Lista `570` (entre `571=1` e `572=1`):** lista TODOS os IDs de pilares, nós, trechos e barras que formam o perímetro fechado da laje.

*(Veja a função `emit_rect_laje` pronta e testada na Seção 4 abaixo!)*

---

### 3.7 Cargas Livres sobre Lajes, Paredes Estruturais, Muros e Protensão

1. **Carga Linear Livre sobre Laje (`ElementoParede` top-level em `ENTITIES`):**
   - Igual ao bloco interno de parede, mas diretamente em `ENTITIES` (sem `520/Parede`), com `240 = CR-Paredes`, `(100,101) → (102,103)`, `700/701/702` e pares opcionais `762/763` (`kgf/cm`).
2. **Carga por Área sobre Laje (`TElementoCargaArea` em `ENTITIES`):**
   - `240 = CR-Paredes`, `100/101` (1º vértice), pares `102/103` repetidos até fechar no 1º vértice, `400 = 1`, `762` (`G2/S/Q/A/AS`), `763` (`kgf/cm²` = `kgf/m² ÷ 10000`), `261/250`, `640 = 3`.
3. **Parede de Contenção (`ElementoParedeEstrut` + `SECTION / PAREDES`):**
   - Em `ENTITIES`: `ElementoParedeEstrut` entre dois `ElementoNo` (`521/522`, espessura `624`, `526 = Contenções`, bloco geotécnico `4700..4717`, `6450/6451 FUROSPAREDE`).
   - Em `SECTION / PAREDES`: `8 / <qtd>`, `0 / TElementoParede`, `784 / PAR1`, `523 / <ID>`.
4. **Cabo de Protensão (`TElementoCaboProtensao` em `ENTITIES`):**
   - Cabeçalho: `6150` (nome `CP1`), `6154` (nº cordoalhas), `6155` (força/cordoalha em `kgf` = `tf × 1000`), `6156` (`0`=Início, `1`=Fim, `2`=Início e Fim).
   - Planta (`8 / POLIGONOCABOPROTENSAO` → `0 / Poligonal` ... `7 / ENDPOLIGONOCABOPROTENSAO`): **ATENÇÃO — coordenadas `(100..103)` multiplicadas por `DADOS_BASE.22` (`cm ÷ 50` na escala `1:50`)!**
   - Perfil vertical (`6161 / PERFISCABOPROTENSAO` ... `6162`): 1 bloco `6259..6260` por trecho com `6250` (`0`=Parábola, `1`=Linear, `2`=Semiparábola), `6251/6252` (abscissas em **`cm` reais**), e 3 excentricidades `E1/E2/E3` (`6350` = cota a partir do TOPO negativa em `cm`, `6351` = `L1/L2/L3` fração decimal, `6352` = distância nominal `cm`, `6353` = `0` Topo / `1` CG / `2` Fundo, `6354` = `h`, `6355` = elevação, `6358` = CG a partir do topo).

---

## 4. Script Python 100% Autocontido Pronto para Copiar e Adaptar (Sem Arquivo Externo!)

Este script completo **não depende de nenhum `.crq` de referência** — ele gera o cabeçalho mínimo de `0` layers direto em código e produz um pavimento válido com **4 pilares** (sendo 2 horizontais rotacionados corretamente a `90°`), **4 vigas** (uma com parede + janela `120×120 cm`, outra com carga acidental `Q = 300 kgf/m`) e **1 laje maciça `h = 10 cm`**.

> **Instrução para o Agente de IA:** copie este script, altere apenas o caminho `OUT_CRQ` e a seção `DADOS DO PAVIMENTO` no final, e execute com `python gerador_crq.py`. Se qualquer `assert` falhar, corrija os dados antes de entregar o arquivo!

```python
import math
import uuid

# ==============================================================================
# 1. CAMINHO DE SAÍDA (não precisa de nenhum .crq de referência!)
# ==============================================================================
OUT_CRQ = "pavimento_gerado.crq"

def build_minimal_header():
    """Cabeçalho mínimo validado no AltoQi Eberick (77 linhas, 0 layers)."""
    return [
        "CRQ",
        "0", "SECTION", "2", "HEADER",
        "10", "AltoQi Eberick",
        "16", "3", "11", "19.000000", "12", "313",
        "19", "0", "17", "0", "18", "pt-BR",
        "13", "", "14", "1",
        "7", "ENDSEC",
        "0", "SECTION", "2", "TABLES",
        "0", "TABLE", "2", "LAYER", "411", "0", "8", "0", "7", "ENDTAB",
        "0", "TABLE", "2", "TRELIÇAS", "207", "0", "8", "0", "7", "ENDTAB",
        "7", "ENDSEC",
        "0", "TABLE", "2", "DIMENSION CONFIG", "8", "9",
        "1350", "0.200000", "1351", "0.100000", "1352", "0.100000",
        "1353", "0", "1354", "0.100000", "1357", "1", "1358", "0",
        "1355", "1", "1356", "0.100000",
        "7", "ENDTAB",
    ]

def f6(v):
    return f"{float(v):.6f}"

def emit(pairs, tag, val):
    pairs.append((str(tag), str(val)))

def pilar_eberick_dims(wx_plan, hy_plan):
    """Garante SEMPRE b <= h (evita Erro L24), rotacionando 90° se pilar horizontal."""
    if wx_plan > hy_plan:
        return hy_plan, wx_plan, 1.570796  # 90° em radianos
    return wx_plan, hy_plan, 0.0

def emit_consolo(pairs, face_num, width, enabled=0, h_c=20.0, d_c=40.0):
    emit(pairs, 5051, "class TElementoConsolo")
    emit(pairs, 5060, face_num); emit(pairs, 5061, enabled); emit(pairs, 5075, 1)
    emit(pairs, 5062, f6(width)); emit(pairs, 5063, f6(h_c)); emit(pairs, 5072, f6(d_c))
    emit(pairs, 5064, f6(20.0)); emit(pairs, 5065, f6(0.0))
    emit(pairs, 5069, 1); emit(pairs, 5070, 1); emit(pairs, 5071, 1)
    emit(pairs, 5067, 2); emit(pairs, 5068, f6(0.0))
    emit(pairs, 5066, 0); emit(pairs, 5073, 0); emit(pairs, 5074, 0)
    emit(pairs, 5051, "END")

def emit_pilar(pairs, eid, name, xc, yc, wx_plan, hy_plan, amb=0, is_fundacao=False):
    b, h, rot = pilar_eberick_dims(wx_plan, hy_plan)
    assert b <= h, f"ERRO L24 no pilar {name}: b={b} > h={h}!"
    cls = "ElPilarFundacao" if is_fundacao else "ElementoPilar"
    emit(pairs, 0, cls); emit(pairs, 3, eid)
    emit(pairs, 240, "CR-Pilares"); emit(pairs, 246, "CR-Textos dos elementos")
    emit(pairs, 100, f6(xc)); emit(pairs, 101, f6(yc))
    emit(pairs, 5050, "class TConjuntoElemConsolo")
    emit_consolo(pairs, 1, h, 0); emit_consolo(pairs, 2, b, 0)
    emit_consolo(pairs, 3, h, 0); emit_consolo(pairs, 4, b, 0)
    emit(pairs, 5050, "END")
    emit(pairs, 610, name); emit(pairs, 626, 0)
    emit(pairs, 620, f6(b)); emit(pairs, 621, f6(0.0))
    emit(pairs, 622, f6(b)); emit(pairs, 623, f6(0.0))
    emit(pairs, 624, f6(0.0)); emit(pairs, 625, f6(h))
    emit(pairs, 607, "1.570796"); emit(pairs, 612, f6(rot))
    emit(pairs, 619, 1); emit(pairs, 527, 0); emit(pairs, 613, 0); emit(pairs, 6800, 5)
    emit(pairs, 104, "0.052950"); emit(pairs, 105, "0.052950")
    emit(pairs, 614, 0); emit(pairs, 615, 0); emit(pairs, 617, f6(0.0)); emit(pairs, 618, 0)
    emit(pairs, 627, 2 if is_fundacao else amb)
    emit(pairs, 777, 0); emit(pairs, 781, 0); emit(pairs, 770, 0); emit(pairs, 782, 1)
    emit(pairs, 261, "0.211800"); emit(pairs, 250, "Arial"); emit(pairs, 251, 0); emit(pairs, 775, 1)
    if is_fundacao:
        emit(pairs, 630, 0); emit(pairs, 5180, 0); emit(pairs, 631, f6(112.0)); emit(pairs, 5183, 0)
        emit(pairs, 5182, f6(0.0)); emit(pairs, 5097, f6(130.0)); emit(pairs, 5181, f6(100.0))
        emit(pairs, 634, 0); emit(pairs, 636, 0); emit(pairs, 638, 1); emit(pairs, 637, 0)
        emit(pairs, 639, f6(60.0)); emit(pairs, 629, f6(360.0)); emit(pairs, 648, f6(360.0))
        emit(pairs, 628, f6(500.0)); emit(pairs, 6100, f6(100.0)); emit(pairs, 6101, 1)
        for t in (5284, 5285, 5286, 5287): emit(pairs, t, f6(0.0))
        emit(pairs, 800, 0); emit(pairs, 801, f6(500.0)); emit(pairs, 802, f6(2.0))
        emit(pairs, 803, f6(0.3)); emit(pairs, 804, f6(0.6))
        for td, tk, val in [(750,756,1),(751,757,1),(752,758,1),(753,759,0),(754,760,0),(755,761,0)]:
            emit(pairs, td, val); emit(pairs, tk, f6(0.0))
        emit(pairs, 633, 0)
        emit(pairs, 4800, "C25"); emit(pairs, 4801, 1); emit(pairs, 4802, 1)
        emit(pairs, 4803, f6(25.0)); emit(pairs, 4804, f6(25.0))
        emit(pairs, 4805, f6(0.0)); emit(pairs, 4806, f6(0.0))
        emit(pairs, 4807, f6(10000.0)); emit(pairs, 4808, f6(0.0)); emit(pairs, 4809, 0)
        emit(pairs, 4810, f6(3000.0)); emit(pairs, 4811, f6(50000.0))
        emit(pairs, 4812, "Concreto"); emit(pairs, 4813, "C-20")
        emit(pairs, 5096, 0); emit(pairs, 5280, 0); emit(pairs, 5290, 0)

def emit_trecho(pairs, eid, id1, id2, bw, h, sx, sy, ex, ey, dx1, dy1, dx2, dy2,
                wall=None, extra_loads=None, vinc1=2, vinc2=2, red1=0.25, red2=0.25):
    """
    wall = (wall_id, altura_cm, esp_cm, gamma_kgf_m3, [(larg_ab, alt_ab), ...])
    extra_loads = [(grupo_str, valor_kgf_m), ...]  # ex: [('Q', 300.0)]
    """
    assert h > 0 and bw > 0, f"Dimensões inválidas da viga: bw={bw}, h={h}"
    emit(pairs, 0, "ElementoTrecho"); emit(pairs, 3, eid)
    emit(pairs, 240, "CR-Vigas"); emit(pairs, 246, "CR-Textos dos elementos")
    emit(pairs, 100, f6(0.0)); emit(pairs, 101, f6(0.0))
    for grp, q_kgf_m in (extra_loads or []):
        assert grp in ("G2", "S", "Q", "A", "AS"), f"Grupo de carga inválido: {grp}"
        emit(pairs, 762, grp); emit(pairs, 763, f6(q_kgf_m / 100.0))  # kgf/m -> kgf/cm
    emit(pairs, 521, id1); emit(pairs, 522, id2)
    emit(pairs, 640, 0); emit(pairs, 641, vinc1); emit(pairs, 642, vinc2)
    if wall is not None:
        wid, wh, wt, gamma_m3, openings = wall
        span = math.hypot(ex - sx, ey - sy)
        assert sum(ow * oh for ow, oh in openings) < span * wh, "Área de aberturas >= parede!"
        emit(pairs, 520, "Parede")
        emit(pairs, 0, "ElementoParede"); emit(pairs, 3, wid); emit(pairs, 240, "CR-Vigas")
        emit(pairs, 100, f6(sx)); emit(pairs, 101, f6(sy))
        emit(pairs, 102, f6(ex)); emit(pairs, 103, f6(ey))
        emit(pairs, 700, f6(wh)); emit(pairs, 701, f6(wt)); emit(pairs, 702, f6(gamma_m3 / 1_000_000.0))
        emit(pairs, 260, 4); emit(pairs, 261, "0.211800"); emit(pairs, 250, "Arial"); emit(pairs, 251, 0)
        emit(pairs, 4914, 0)
        for ow, oh in openings:
            emit(pairs, 520, "Abertura"); emit(pairs, 690, f6(ow)); emit(pairs, 691, f6(oh)); emit(pairs, 520, "End Abertura")
        emit(pairs, 7, "END Parede")
    emit(pairs, 643, f6(0.0))
    emit(pairs, 644, f6(dx1)); emit(pairs, 645, f6(dy1))
    emit(pairs, 646, f6(dx2)); emit(pairs, 647, f6(dy2))
    emit(pairs, 5470, 0); emit(pairs, 626, 0)
    for t in (620, 621, 622, 623): emit(pairs, t, f6(0.0))
    emit(pairs, 624, f6(bw)); emit(pairs, 625, f6(h)); emit(pairs, 607, "1.570796")
    emit(pairs, 655, 0); emit(pairs, 652, f6(0.0)); emit(pairs, 653, f6(0.0))
    emit(pairs, 654, 0); emit(pairs, 656, 0)
    emit(pairs, 805, f6(red1)); emit(pairs, 806, f6(red2)); emit(pairs, 807, 0); emit(pairs, 808, 0)
    for ext_t in (5133, 5134):
        emit(pairs, ext_t, "class TExtremidadeTrecho")
        emit(pairs, 5130, 0); emit(pairs, 5131, f6(0.0)); emit(pairs, 5132, 1)
        emit(pairs, ext_t, "END")
    emit(pairs, 261, "0.211800"); emit(pairs, 250, "Arial"); emit(pairs, 251, 0)
    emit(pairs, 816, 0); emit(pairs, 817, 1); emit(pairs, 818, "0.003000"); emit(pairs, 819, "0.150000")
    emit(pairs, 824, f6(0.0)); emit(pairs, 825, f6(0.0)); emit(pairs, 6060, f6(0.0)); emit(pairs, 6062, 1)

def emit_viga(pairs, name, trecho_ids, amb=0):
    emit(pairs, 0, "ElementoViga"); emit(pairs, 660, name); emit(pairs, 661, 0)
    emit(pairs, 662, amb); emit(pairs, 663, 1); emit(pairs, 5401, 0); emit(pairs, 842, 1)
    emit(pairs, 6301, -1); emit(pairs, 658, 0); emit(pairs, 649, 0); emit(pairs, 657, f6(30.0))
    emit(pairs, 5400, "337000003727550702683655951914398384128.000000")
    for tid in trecho_ids: emit(pairs, 523, tid)
    emit(pairs, 6570, 0)

def emit_rect_laje(pairs, eid, name, x1, y1, x2, y2, bw, h_cm, acid_m2, rev_m2,
                   edges_and_vinc, contour_ids, amb=0, elev=0.0):
    """edges_and_vinc = [(trecho_id, 671_vinc), ...] (0=livre, 1=apoiado, 2=engastado laje, 3=engastado viga)"""
    sx, sy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    hb = bw / 2.0
    pin  = [(x1+hb, y1+hb), (x2-hb, y1+hb), (x2-hb, y2-hb), (x1+hb, y2-hb), (x1+hb, y1+hb)]
    pmid = [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]
    pout = [(x1-hb, y1-hb), (x2+hb, y1-hb), (x2+hb, y2+hb), (x1-hb, y2+hb), (x1-hb, y1-hb)]

    emit(pairs, 0, "ElementoLajeContornoComPilar"); emit(pairs, 3, eid)
    emit(pairs, 240, "CR-Lajes"); emit(pairs, 246, "CR-Textos dos elementos")
    emit(pairs, 100, f6(0.0)); emit(pairs, 101, f6(0.0))
    for tid, vinc in edges_and_vinc: emit(pairs, 523, tid); emit(pairs, 671, vinc)
    emit(pairs, 670, name); emit(pairs, 102, f6(0.0)); emit(pairs, 103, f6(0.0))
    emit(pairs, 672, f6(h_cm)); emit(pairs, 673, 3)  # 3 = Maciça
    emit(pairs, 430, "TR 08844"); emit(pairs, 431, f6(8.0)); emit(pairs, 432, f6(8.0))
    emit(pairs, 433, 11); emit(pairs, 434, 4); emit(pairs, 435, 4); emit(pairs, 437, "0.009070")
    emit(pairs, 439, 6); emit(pairs, 438, f6(20.0)); emit(pairs, 440, f6(27.88)); emit(pairs, 441, f6(21.64))
    emit(pairs, 674, f6(acid_m2 / 10000.0)); emit(pairs, 675, f6(rev_m2 / 10000.0))
    emit(pairs, 677, f6(5.0)); emit(pairs, 678, f6(max(1.0, h_cm - 5.0)))
    emit(pairs, 679, f6(9.0)); emit(pairs, 680, f6(9.0)); emit(pairs, 681, f6(40.0)); emit(pairs, 682, f6(40.0))
    emit(pairs, 683, "0.000020"); emit(pairs, 684, "1.570796326795")
    emit(pairs, 685, "337000003727550702683655951914398384128.000000")
    emit(pairs, 686, "337000003727550702683655951914398384128.000000")
    emit(pairs, 687, f6(elev)); emit(pairs, 667, amb); emit(pairs, 668, f6(0.0)); emit(pairs, 669, f6(0.0))
    emit(pairs, 705, 1); emit(pairs, 706, f6(sx)); emit(pairs, 707, f6(sy))
    emit(pairs, 4900, 1); emit(pairs, 4901, f6(400.0)); emit(pairs, 4902, f6(200.0)); emit(pairs, 4903, 1)
    emit(pairs, 4904, f6(12.0)); emit(pairs, 4905, f6(2.0)); emit(pairs, 4906, "0.005000")
    emit(pairs, 4907, "0.250000"); emit(pairs, 4908, f6(min(x2 - x1, y2 - y1)))
    for t, v in [(4913,0),(4909,1),(4914,0),(4943,0),(5300,0),(6564,0),(4980,0)]: emit(pairs, t, v)
    emit(pairs, 261, "0.211800"); emit(pairs, 250, "Arial"); emit(pairs, 251, 0); emit(pairs, 540, 1)
    emit(pairs, 554, f6(sx)); emit(pairs, 555, f6(sy)); emit(pairs, 556, f6(sx)); emit(pairs, 557, f6(sy))
    emit(pairs, 558, 0); emit(pairs, 559, 0)
    for ot, ct, poly in [(560,561,pin),(562,563,pmid),(564,565,pout),(566,567,pmid)]:
        emit(pairs, ot, 1)
        for px, py in poly: emit(pairs, 568, f6(px)); emit(pairs, 569, f6(py)); emit(pairs, 579, 0)
        emit(pairs, ct, 1)
    emit(pairs, 571, 1)
    for cid in contour_ids: emit(pairs, 570, cid)
    emit(pairs, 572, 1); emit(pairs, 541, 1); emit(pairs, 542, 1); emit(pairs, 543, 1); emit(pairs, 708, 0)

def write_crq(path, ent_pairs, ent_count, viga_pairs, viga_count):
    out = build_minimal_header()
    out += ["0", "SECTION", "2", "ENTITIES", "8", str(ent_count)]
    for k, v in ent_pairs: out += [k, v]
    out += ["7", "ENDSEC"]
    out += [
        "0", "SECTION", "2", "DADOS_BASE",
        "20", "", "4505", str(uuid.uuid4()).upper(),
        "26", "0", "22", "0.020000", "23", "5", "27", "1020", "24", "0", "25", "1",
        "7", "ENDSEC",
    ]
    out += ["0", "SECTION", "2", "VIGAS", "8", str(viga_count)]
    for k, v in viga_pairs: out += [k, v]
    out += ["7", "ENDSEC"]
    out += [
        "0", "SECTION", "2", "PAREDES", "8", "0", "7", "ENDSEC",
        "0", "SECTION", "2", "FUNDACOESASSOCIADAS", "7", "ENDSEC",
        "0", "SECTION", "2", "PAREDESALVENARIA", "8", "0", "7", "ENDSEC",
        "7", "EOF",
    ]
    with open(path, "w", encoding="latin-1", newline="") as f:
        f.write("\r\n".join(out) + "\r\n")

# ==============================================================================
# 2. DADOS DO PAVIMENTO EXEMPLO (1 vão retangular 400 x 300 cm)
# ==============================================================================
ep, vp = [], []
# Pilares: (id, nome, X, Y, largura_X_planta, altura_Y_planta)
emit_pilar(ep, 1, "P1",   0.0,    0.0, 30.0, 15.0)  # horizontal -> vira 15x30 rot 90°!
emit_pilar(ep, 2, "P2", 400.0,    0.0, 30.0, 15.0)  # horizontal -> vira 15x30 rot 90°!
emit_pilar(ep, 3, "P3",   0.0, -300.0, 15.0, 30.0)  # vertical   -> 15x30 rot 0°
emit_pilar(ep, 4, "P4", 400.0, -300.0, 15.0, 30.0)  # vertical   -> 15x30 rot 0°

# Vigas (15x40 cm):
# V201 (P1->P2): com parede h=270 cm, e=15 cm, 1292 kgf/m³ e janela 120x120 cm (id parede = 6)
emit_trecho(ep, 5, 1, 2, 15.0, 40.0, 15.0, 0.0, 385.0, 0.0, +15.0, 0.0, -15.0, 0.0,
            wall=(6, 270.0, 15.0, 1292.0, [(120.0, 120.0)]))
emit_viga(vp, "V201", [5], amb=0)

# V202 (P3->P4): com carga acidental extra Q = 300 kgf/m
emit_trecho(ep, 7, 3, 4, 15.0, 40.0, 7.5, -300.0, 392.5, -300.0, +7.5, 0.0, -7.5, 0.0,
            extra_loads=[("Q", 300.0)])
emit_viga(vp, "V202", [7], amb=0)

# V203 (P1->P3) e V204 (P2->P4): verticais sem parede
emit_trecho(ep, 8, 1, 3, 15.0, 40.0,   0.0, -7.5,   0.0, -285.0, 0.0, -7.5, 0.0, +15.0)
emit_viga(vp, "V203", [8], amb=0)
emit_trecho(ep, 9, 2, 4, 15.0, 40.0, 400.0, -7.5, 400.0, -285.0, 0.0, -7.5, 0.0, +15.0)
emit_viga(vp, "V204", [9], amb=0)

# Laje Maciça L201 (h=10 cm, Q=150 kgf/m², Revestimento=100 kgf/m²)
emit_rect_laje(ep, 10, "L201", 0.0, -300.0, 400.0, 0.0, 15.0, 10.0, 150.0, 100.0,
               edges_and_vinc=[(7, 1), (9, 1), (5, 1), (8, 1)],
               contour_ids=[3, 7, 4, 9, 2, 5, 1, 8], amb=0)

write_crq(OUT_CRQ, ep, 10, vp, 4)
print("Gerado com sucesso:", OUT_CRQ)
```

---

## 5. Checklist de Validação Obrigatória Antes de Entregar o `.crq`

O agente deve conferir **todos os 10 itens abaixo** (preferencialmente via `assert` no próprio script):

1. **Assinatura e formato:** arquivo começa com `CRQ\r\n`, termina com `7\r\nEOF\r\n`, encoding `latin-1` e `CRLF`.
2. **IDs únicos (`tag 3`):** nenhum ID duplicado em `ENTITIES` (lembrando que `ElementoParede` embutida e `Poligonal` de cabo também consomem IDs da mesma sequência!).
3. **Sem Erro L24:** 100% dos pilares retangulares têm `620 <= 625` (`b <= h`), com pilares horizontais rotacionados `90°` (`612 = 1.570796`). Pilares em L respeitam `b1, h1 >= 12` e `b >= b1+5, h >= h1+5`.
4. **Alturas de vigas e balanços:** `625 > 0` (sugestão prática: múltiplos de `10 cm`, não obrigatório); toda laje em balanço possui engaste explícito na viga (`671 = 3`) ou em laje adjacente estruturalmente compatível (`671 = 2` em ambas as lajes, respeitando o sentido das vigotas em lajes unidirecionais).
5. **Topologia íntegra:** todo `521` e `522` de `ElementoTrecho`/`ElementoBarra` existe em `ENTITIES`; todo `523` de `ElementoViga` corresponde a um `ElementoTrecho` existente (e **nunca** a um `ElementoBarra`!).
6. **Offsets coerentes:** `644..647` levam do centro do pilar até a face do apoio (e são `0, 0` em `ElementoNo`).
7. **Paredes e aberturas:** `702` em `kgf/cm³` (`÷ 1.000.000`); soma das áreas das aberturas (`690 × 691`) estritamente menor que `L_trecho × H_parede`.
8. **Cargas em unidades corretas:** `ElementoTrecho.763` em `kgf/cm` (`÷ 100`), `Laje.674/675` e `TElementoCargaArea.763` em `kgf/cm²` (`÷ 10.000`), `Cabo.6155` em `kgf` (`tf × 1000`).
9. **Lajes fechadas e semente interna:** todos os 4 polígonos `560..566` fecham (`vértice[0] == vértice[-1]`), a semente `(556, 557)` está no interior do polígono e engastes entre lajes (`671 = 2`) estão marcados nas **duas** lajes adjacentes.
10. **Conferência visual:** planta gerada em `.png` (pilares + vigas + lajes + nomes) conferida contra a arquitetura antes de importar no Eberick.

