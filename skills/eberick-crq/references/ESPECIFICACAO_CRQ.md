# Especificação Técnica do Formato `.crq` (AltoQi Eberick)

> **Propósito:** Referência viva, compacta e livre de ambiguidades para modelos de IA e scripts que precisem **ler, validar ou gerar** arquivos `.crq` (Croqui de pavimento do AltoQi Eberick).
> **Base observada:** AltoQi Eberick 2026 Infinity (versão de formato `19.000000`, `pt-BR`) — validado nos croquis `croqui_01.crq` a `croqui_04.crq`, no ciclo completo de **geração → importação → reexportação** (séries `01..10`) e na bateria de validação de elementos (`croquis/testes_completos/teste_01..05`).
> **Convenção de confiança:**
> - `[OK]` Confirmado por múltiplos exemplos e/ou correspondência direta 1:1 com a interface do Eberick.
> - `[OBS]` Observado em exemplo único ou valor padrão; sem evidência contrária, mas requer confirmação ao variar.
> - `[TBD]` Ainda não mapeado ou sem exemplo suficiente.

---

## 1. Sintaxe Léxica, Encoding e Unidades

- **Encoding / Quebra de linha:** `Windows-1252` (`latin-1` compatível), `CRLF` (`\r\n`).
- **Linha 1:** literal `CRQ` (assinatura do arquivo).
- **Linha 2 em diante:** sequência estrita de pares `(tag_numérica \r\n valor \r\n)`.
- **Precisão numérica:** floats formatados com 6 casas decimais (`0.000000`), exceto alguns ângulos/constantes (ex.: tag `684` com 12 casas).
- **Valor sentinela "não definido" (`FLT_MAX` aprox.):** `337000003727550702683655951914398384128.000000` (usado em `5400`, `685`, `686`).

### Tabela de Unidades Internas `[OK]`

| Grandeza | Unidade na UI | Unidade no `.crq` | Conversão (`UI → CRQ`) |
|---|---|---|---|
| Coordenadas, dimensões, elevações, alturas | `cm` | `cm` | `× 1` |
| Ângulos (rotação, abertura, direção de nervura) | `graus (°)` | `radianos` (anti-horário) | `× π / 180` |
| Cargas lineares extras em vigas (`763`) | `kgf/m` | `kgf/cm` | `÷ 100` |
| Cargas de área em lajes (`674`, `675`) | `kgf/m²` | `kgf/cm²` | `÷ 10.000` |
| Peso específico de parede (`702`) | `kgf/m³` | `kgf/cm³` | `÷ 1.000.000` |
| Força por cordoalha de protensão (`6155`) | `tf` | `kgf` | `× 1.000` |
| Vértices da `Poligonal` de cabos (`100..103` em `TElementoCaboProtensao`) | `cm` (planta) | unidades de papel (`cm × escala 22`, ex. `× 0.02` em `1:50`) | `× DADOS_BASE.22` |
| Mola de apoio (`756..761`) | padrão Eberick | valor numérico direto (ex.: `5000.0`) `[OBS]` | `× 1` |

---

## 2. Estrutura de Seções do Arquivo

Ordem fixa das seções (todas delimitadas por `0 / SECTION` ... `7 / ENDSEC`, exceto `TABLE DIMENSION CONFIG` que fica fora de `SECTION`):

1. `SECTION / HEADER`: metadados (`10` software — aceita apenas `AltoQi Eberick`, sem sufixo de versão, `11` versão `19.000000`, `18` `pt-BR`, etc.).
2. `SECTION / TABLES`:
   - `TABLE / LAYER`: na exportação do Eberick traz 164 camadas padrão (`411=164`, `8=164`, ~1.978 linhas). **Porém, na importação, o Eberick aceita perfeitamente `411=0`, `8=0` (0 layers!)**, mesclando os layers do projeto aberto (`teste_07_cabecalho_minimo_0layers`).
   - `TABLE / TRELIÇAS`: vazia (`207=0`, `8=0`) mesmo quando há laje treliçada (`L1_1_1` usa `TR 08844` inline na entidade da laje).
3. `TABLE / DIMENSION CONFIG`: 9 parâmetros (`1350..1358`). Idêntica nos 4 croquis.
4. `SECTION / ENTITIES`: elementos geométricos/estruturais do croqui.
   - Inicia com `8 / <contador>`. **Atenção:** o valor de `8` pode ser maior que o número de entidades top-level listadas (ex.: `croqui_03` tem `8=7` para 3 entidades; `croqui_04` tem `8=82` para 55 entidades). Comporta-se como contador histórico/interno de objetos criados `[OBS]`.
5. `SECTION / DADOS_BASE`: GUID do croqui (`4505`), escala (`22=0.020000`), configurações base.
6. `SECTION / VIGAS`: agrupa `ElementoTrecho` em vigas nomeadas (`ElementoViga`). Também inicia com `8 / <contador>` (em `croqui_04`: `8=14` para 11 vigas).
7. `SECTION / PAREDES`: agrupa trechos de **paredes estruturais / contenção** (`ElementoParedeEstrut` de `ENTITIES`) em paredes nomeadas (`0 / TElementoParede`, `784` nome ex. `PAR1`, `523` ID do trecho). *(Não confundir com `ElementoParede` de carga de alvenaria.)*
8. `SECTION / FUNDACOESASSOCIADAS`: agrupa fundações associadas em blocos `0 / TFundacoesAssociadas` com pares repetidos `5001 / <ID do ElPilarFundacao>`.
9. `SECTION / PAREDESALVENARIA`: vazia (`8=0`) nos testes (módulo de Alvenaria Estrutural).
10. `7 / EOF`.

---

## 3. Regras Críticas de Parsing (Blocos Aninhados)

**NUNCA** divida entidades em `ENTITIES` simplesmente quebrando toda vez que `tag == 0`! Existem 4 blocos aninhados internos:

1. **Consolos (`5050`):** inicia em `5050 / class TConjuntoElemConsolo` e termina em `5050 / END`. Contém 2 ou 4 sub-blocos `5051 / class TElementoConsolo` ... `5051 / END`. Presente em `ElementoPilar`, `ElPilarFundacao` e `ElementoNo`.
2. **Extremidades de trecho (`5133` e `5134`):** `5133 / class TExtremidadeTrecho` ... `5133 / END` e `5134 / class TExtremidadeTrecho` ... `5134 / END`. Presente em `ElementoTrecho`.
3. **Carga de parede embutida em viga (`520 / Parede`):** `[OK — CRÍTICO]`
   - Aparece **no meio** de `ElementoTrecho` (logo após a tag `642`, antes da `643`).
   - Estrutura:
     ```text
     520
     Parede
     0
     ElementoParede
     ... (tags da parede, incluindo seu próprio ID na tag 3) ...
     7
     END Parede
     ```
   - Após `7 / END Parede`, as tags restantes (`643..6062`) continuam pertencendo ao **`ElementoTrecho` pai**.
4. **Poligonal embutida em cabo de protensão (`8 / POLIGONOCABOPROTENSAO`):** `[OK — CRÍTICO]`
   - Aparece dentro de `TElementoCaboProtensao` (logo após `6156`), iniciando `0 / Poligonal` (com seu próprio ID em `3`) e encerrando em `7 / ENDPOLIGONOCABOPROTENSAO`, seguido do bloco `6161 / PERFISCABOPROTENSAO ... 6162 / ENDPERFISCABOPROTENSAO` e do rodapé `6163..6167`, todos pertencentes ao **`TElementoCaboProtensao` pai**.

---

## 4. Grafo de Topologia e Relacionamentos por ID

Todos os elementos em `ENTITIES` possuem um ID inteiro único na tag `3`. O croqui é um **grafo topológico**:

```text
Nós de apoio (têm coordenadas absolutas 100, 101):
  ├── ElementoPilar      (tag 3 = ID)
  ├── ElPilarFundacao    (tag 3 = ID)  [Pilar de fundação | Fundação | Estaca isolada]
  └── ElementoNo         (tag 3 = ID)  [Apoio viga-viga ou ponta de balanço]
           ▲
           │ referenciados por 521 (início) e 522 (fim)
           │
Elementos lineares (NÃO dependem de 100/101 para posicionar os nós):
  ├── ElementoTrecho     (tag 3 = ID)  ──► agrupados em SECTION VIGAS via ElementoViga.523
  └── ElementoBarra      (tag 3 = ID)  ──► bordo livre (espessura 0); NÃO vai para SECTION VIGAS
           ▲
           │ referenciados por pares (523 = ID, 671 = apoio) + lista 570 (todos os IDs do contorno)
           │
Elementos de superfície:
  └── ElementoLajeContornoComPilar (tag 3 = ID)
```

---

## 5. Especificação das Entidades

### 5.1 `ElementoPilar`

| Tag | Tipo | Significado | Valores / Fórmula | Status |
|---|---|---|---|---|
| `3` | int | ID único da entidade | sequencial | `[OK]` |
| `240` | str | Layer do elemento | `CR-Pilares` | `[OK]` |
| `246` | str | Layer do texto | `CR-Textos dos elementos` | `[OK]` |
| `100`, `101` | float | Coordenada `(X, Y)` do **ponto fixo** (`cm`) | Ver tag `613` abaixo! | `[OK]` |
| `5050..5050` | bloco | `TConjuntoElemConsolo` (4 faces `5060 = 1..4`) | `5061=0` (sem consolo), `5062` = largura da face | `[OK]` |
| `610` | str | Nome do pilar | Ex.: `P1`, `P3` | `[OK]` |
| `626` | int | **Tipo de seção** (todos os 9 tipos) | `0`=Retangular, `1`=Seção T, `2`=Seção I, `4`=Seção L, `6`=Retangular Vazada, `7`=Seção U, `8`=Seção + (Cruz), `9`=Circular (`b=0` maciça ou `b=d_int` vazada), `10`=Seção L aberto (`607`=abertura em rad) | `[OK]` |
| `620` | float | Dimensão `b` (ou `d_int` em Circular) | `cm` (`0` se circular maciça) | `[OK]` |
| `621` | float | Dimensão `h1` (Seções L, T, I, U, +, RVaz, L aberto) | `cm` (`0` em Ret/Circ) | `[OK]` |
| `622` | float | Espelho de `620` (`b`) | `cm` | `[OK]` |
| `623` | float | Espelho de `621` (`h1`) | `cm` | `[OK]` |
| `624` | float | Dimensão `b1` (Seções L, T, I, U, +, RVaz, L aberto) | `cm` (`0` em Ret/Circ) | `[OK]` |
| `625` | float | Dimensão `h` (ou `d_ext` em Circular) | `cm` | `[OK]` |
| `607` | float | Ângulo de abertura | `rad` (`1.570796` = 90° padrão; ex. `2.094395` = 120° em `L aberto`) | `[OK]` |
| `612` | float | Ângulo de rotação (anti-horário) | `rad` (`30°=0.523599`, `90°=1.570796`, `315°=5.497787`) | `[OK]` |
| `619` | int | **Vínculo do pilar** | `0`=Rotulado, `1`=Engastado, `2`=Apenas MB, `3`=Apenas MH | `[OK]` |
| `527` | int | **Verticalidade** | `0`=Automático, `1`=Inclinado, `2`=Vertical | `[OK]` |
| `613` | int | **Ponto / Vértice fixo** do pilar (local, anti-horário) | `0`=Centro, `1`=Inf-Esq, `2`=Inf-Meio, `3`=Inf-Dir, `4`=Dir-Meio, `5`=Sup-Dir, `6`=Sup-Meio, `7`=Sup-Esq, `8`=Esq-Meio | `[OK]` |
| `6800` | int | Posicionamento/quadrante visual do texto | `1`, `5`, `7` | `[OBS]` |
| `104`, `105` | float | Deslocamento relativo do texto | Ex.: `0.070600` ou `0.052950` | `[OBS]` |
| `614`, `615` | int | Alinhamento/deslocamento discreto do texto | Padrão `0, 0` (`2, 2` em `P12`) | `[OBS]` |
| `617` | float | **Elevação** | `cm` (pode ser negativo, ex.: `-20.0`) | `[OK]` |
| `618` | int | Flag interna (detalhamento contínuo no lance) | `0` | `[OBS]` |
| `627` | int | **Ambiente** | `0`=Externo, `1`=Interno, `2`=Contato com solo | `[OK]` |
| `777`, `781` | int | Flags internas de modelo | `0` | `[OBS]` |
| `770` | int | **Usar capitel** | `0`=Não, `1`=Sim *(quando `1`, seguem-se `771..774` e `778..780`)* | `[OK]` |
| `771..774` | float | **Geometria do capitel** *(só se `770=1`)* | `771`=`b` (cm), `772`=`h` (cm), `773`=`Espessura` (cm), `774`=`Rotação` (rad); seguidos de `778=0`, `779=0.0`, `780=0.0` | `[OK]` |
| `782` | int | Manter seção constante na prumada | `1`=Marcado, `0`=Desmarcado | `[OK]` |
| `261,250,251` | mixed | Altura/fonte/estilo do texto | `0.211800` ou `0.282400`, `Arial`, `0` | `[OK]` |
| `775` | int | Flag final padrão do pilar | `1` | `[OBS]` |

**Regra do Ponto Fixo (`613`) vs Centro do Pilar `[OK]`:**
O índice `613` é definido no **sistema local** do pilar (`b × h` antes da rotação `612`), percorrendo o perímetro no sentido **anti-horário** a partir do canto inferior esquerdo (`1..8`), com `0` no centro:
- `0` = Centro; `1` = Inf-Esq (`-b/2, -h/2`); `2` = Inf-Meio (`0, -h/2`); `3` = Inf-Dir (`+b/2, -h/2`); `5` = Sup-Dir (`+b/2, +h/2`); `6` = Sup-Meio (`0, +h/2`).
- Ao gerar `.crq` programaticamente, use `613 = 0` (centro) e **respeite obrigatoriamente a regra `b <= h` usando rotação `612 = 1.570796` (90°) para pilares horizontais** (ver Seção 6).
*(Importante: os offsets `644..647` dos trechos de viga são sempre medidos em coordenadas globais a partir de `(100, 101)` do ponto fixo `613`, não necessariamente do centro!)*

#### Regras Obrigatórias de Geometria de Pilares (`Erro L24`) `[OK — CRÍTICO]`
O Eberick valida rigorosamente as dimensões da seção dos pilares; violações geram **`Erro L24 - O Pilar Pn está com seção inconsistente`**:
- **Seção Retangular (`626 = 0`):** **`b <= h` SEMPRE** (`620 <= 625`).
  - **NUNCA** gravar `b = 30, h = 15, 612 = 0` para um pilar horizontal (`30 cm` em X × `15 cm` em Y)!
  - **Forma correta:** gravar `620 = 622 = 15.000000`, `625 = 30.000000` e **`612 = 1.570796`** (`90°`, ou `4.712389` = `270°`). Com `613 = 0`, o retângulo físico ocupado em planta é `[Xc - h/2, Xc + h/2] × [Yc - b/2, Yc + b/2]` (`30 × 15 cm`).
- **Seção L (`626 = 4`):** (referência visual: `imagens/croqui_04/P3 em 200,400.png`)
  - Pernas do L: **`b1 >= 12 cm`** (`624 >= 12.0`) e **`h1 >= 12 cm`** (`621 = 623 >= 12.0`).
  - Dimensões totais: **`b >= b1 + 5 cm`** (`620 >= 624 + 5`) e **`h >= h1 + 5 cm`** (`625 >= 621 + 5`).

---

### 5.2 `ElPilarFundacao` (Pilar de Fundação, Fundação Direta/Bloco/Sapata e Estaca Isolada)

Herda **todas** as tags de `ElementoPilar` (`3` até `775`) e adiciona o bloco de fundação (`630` até `5290`+).

#### Matriz de Classificação dos Subtipos `[OK]`

| Elemento na UI | `630` | `637` | `634` | `5183` | `5280` | `5290` | `626` | Dimensões em `620/622/625` |
|---|---|---|---|---|---|---|---|---|
| **Pilar de Fundação — Bloco** | `0` | `0` | `0` | `0` | `0` | `0` | seção pilar | Seção do pilar (`b, b, h`) |
| **Pilar de Fundação — Tubulão** | `0` | **`1`** | `0` | `0` | `0` | `0` | seção pilar | Seção do pilar (`631=200` auto) |
| **Pilar de Fundação — Sapata** | `1` | `0` | `0` | `0` | `0` | `0` | seção pilar | Seção do pilar (`5284..5287` pré-dim.) |
| **Pilar de Fundação — Sapata de Divisa** | `1` | `0` | **`1`** | `0` | `0` | `0` | seção pilar | Seção do pilar |
| **Fundação Associada (Sapata)** | `1` | `0` | `0` | `2` | `0` | `0` | seção pilar | Agrupada em `SECTION / FUNDACOESASSOCIADAS` (`5284..5287` na principal) |
| **Fundação — Bloco (1 ou N estacas)** | `0` | `0` | `0` | `2` | **`1`** | `0` | `0` | Dimensão do bloco em planta (`LB, LB, LH`) |
| **Fundação — Sapata** | `1` | `0` | `0` | `2` | `0` | **`1`** | `0` | Colarinho (`5294=1`) ou base `Lado B/H` (`5294=0`) |
| **Estaca Isolada** | `2` | `0` | `0` | `0` | `0` | `0` | `9` (circ.) | Seção da estaca (`0, 0, D`) |

#### Tags Específicas de `ElPilarFundacao`

| Tag | Significado | Valores observados | Status |
|---|---|---|---|
| `630` | Tipo base da fundação | `0`=Bloco (ou Tubulão se `637=1`), `1`=Sapata, `2`=Estaca isolada | `[OK]` |
| `5180` | Modo da altura da barra | `0`=Auto (`P12..P15`, `P11`), `1`=Fixo (`P1`, `E1`, `E2`, `P10`) | `[OK]` |
| `631` | Altura da barra / `hb` / `H1` (`cm`) | `130` (P1/E1/Sapata), `200` (Tubulão auto), `500` (E2), `112` (Bloco auto), `100` (P2/P10), `45` (P11) | `[OK]` |
| `5183` | Modo estrutural | `0`=Pilar de fundação / Estaca isolada, `2`=Fundação direta / Associada | `[OK]` |
| `5182` | Rotação relativa da fundação | `0.000000` | `[OBS]` |
| `5097` | Profundidade `df` (`cm`) | `130.0` (P1/P12..P15/E1/E2), `100.0` (P10), `45.0` (P11) | `[OK]` |
| `5181` | **Altura do arranque `ha`** (`cm`) | `0.0` (P1), `100.0` (P12..P15) | `[OK]` |
| `634` | **Sapata de divisa** | `0`=Não, `1`=Sim (quando `630=1`) | `[OK]` |
| `636` | Flag interna (rotação/associação auxiliar) | `0` | `[OBS]` |
| `637` | **Subtipo Tubulão** | `0`=Bloco (padrão), **`1`=Tubulão** (quando `630=0`) | `[OK]` |
| `638` | **Tipo de bloco** (nº/arranjo de estacas) | `1`=1 estaca (`P2`), `2`=2 estacas (`P10`) | `[OK]` |
| `639,629,648,628,6100,6101` | Parâmetros padrão de tubulão/estaca | `639`=`60` (diâm. fuste cm), `629/648`=`360` (base/limites), `628`=`500`, `6100`=`100`, `6101`=`1` | `[OBS]` |
| `5284..5287` | Pré-dimensão da sapata / sapata associada (`cm`) | `5284`=Lado X (`60` isolada / `260` associada), `5285`=Lado Y (`80`), `5286`=`H0` (`20`), `5287`=`H1` (`25`) | `[OK]` |
| `800..804` | Parâmetros padrão de sapata/solo | `0, 500, 2.0, 0.30, 0.60` | `[TBD]` |
| `750,751,752` | Restrição apoio $T_x, T_y, T_z$ | `0`=Livre, `1`=Fixo, `2`=Mola (elástico) | `[OK]` |
| `753,754,755` | Restrição apoio $R_x, R_y, R_z$ | `0`=Livre, `1`=Fixo, `2`=Mola | `[OK]` |
| `756..761` | Constantes de mola ($K_{Tx}..K_{Rz}$) | `0.0` (rígido/livre); `5000.0` em `756,757` (`E2` elástico padrão) | `[OK]` |
| `633` | Preset do vínculo de apoio / discretização | `0`=Rotulado, `1`=Engastado (`E1`), `3`=Elástico padrão / Discretizado (`E2`) | `[OK]` |
| `4800..4813` | Catálogo da estaca | `4800`=`C25`, `4801`=`1` (circular), `4803/4804`=`25.0` cm, `4807`=`10000`, `4812`=`Concreto`, `4813`=`C-20` | `[OK]` |
| `5096` | Flag considerar estacas no modelo | `0` | `[OBS]` |

#### Sub-bloco Explícito de Bloco (quando `5280 = 1`) `[OK]`
- `5281`: `Esp. B` (`cm`) — `0.0` (1 estaca), `75.0` (2 estacas)
- `5282`: `Esp. H` (`cm`) — `0.0`
- `5283`: `hb` (`cm`) — `100.0`
- Relação geométrica observada: `LB = Esp.B + D + 2·CB` (`75 + 25 + 30 = 130`), `LH = Esp.H + D + 2·CB` (`0 + 25 + 30 = 55`).

#### Sub-bloco Explícito de Sapata (quando `5290 = 1`) `[OK]`
- `5291`: `Lado B` (`80.0` cm)
- `5292`: `Lado H` (`100.0` cm)
- `5293`: `Altura maior H1` (`45.0` cm)
- `5294`: `Usar colarinho` (`1`=Sim, `0`=Não)
- `5295`: `Altura menor H0` (`30.0` cm)
- `5296`: `LB Colarinho` (`20.0` cm)
- `5297`: `LH Colarinho` (`30.0` cm)
- `5298`, `5299`: Excentricidades `B`, `H` (`0.0`, `0.0` cm)
- `5288`: Excentricidade manual (`0`=Não)
- `5289`: Posição na grade 3×3 de excentricidades (`0`=Sup-Esq, `4`=Centro; quando `5294=0` sem colarinho, `5295=H1`, `5296=Lado B`, `5297=Lado H`)

#### `SECTION / FUNDACOESASSOCIADAS` `[OK]`
Quando dois ou mais `ElPilarFundacao` são associados (ex.: sapata associada ligando `id=6` e `id=7`), grava-se na seção `FUNDACOESASSOCIADAS`:
```text
0
TFundacoesAssociadas
5001
6
5001
7
```
*(Repetir `0 / TFundacoesAssociadas` para cada conjunto associado; `5001` lista o ID de cada `ElPilarFundacao` membro.)*

*(Obs. sobre `E2` com "Discretizar estaca" usando configuração padrão do projeto: não são gravadas tags extras de tabela de solo no `.crq`; apenas `631=500`, `633=3` e molas `750/751=2`, `756/757=5000`.)*

---

### 5.3 `ElementoNo`

Usado em apoios sem pilar (encontro viga-viga ou ponta livre de balanço):
- `3`: ID único.
- `240`: `CR-Vigas`.
- `100`, `101`: Coordenadas globais `(X, Y)` em `cm` `[OK]`.
- `5050..5050`: `TConjuntoElemConsolo` padrão com 2 faces (`5060 = 2` e `4`, `5061 = 1`).

---

### 5.4 `ElementoTrecho` e `ElementoParede` (embutida)

| Tag | Significado | Valores / Regra | Status |
|---|---|---|---|
| `3` | ID único do trecho | Referenciado por `ElementoViga.523` e `Laje.523` | `[OK]` |
| `240`, `246` | Layers | `CR-Vigas`, `CR-Textos dos elementos` | `[OK]` |
| `100`, `101` | Ponto auxiliar / texto (NÃO define nós!) | Frequentemente `0.0, 0.0` (ou pos. texto em cópias) | `[OK]` |
| `762`, `763` | **Opcional (repetível!) — Carga(s) extra(s) linear(es) no trecho** *(logo após `101`, antes de `521`)* | Pares consecutivos `(762, 763)` — 1 par por grupo de ação: **`G2`**=Adicional (perm.), **`S`**=Solo, **`Q`**=Acidental, **`A`**=Água, **`AS`**=Subpressão; `763` = valor em **`kgf/cm`** (`600 kgf/m` → `6.000000`) | `[OK]` |
| `521` | **ID do apoio inicial** | ID de `ElementoPilar`, `ElPilarFundacao` ou `ElementoNo` | `[OK]` |
| `522` | **ID do apoio final** | ID de `ElementoPilar`, `ElPilarFundacao` ou `ElementoNo` | `[OK]` |
| `640` | Flag geométrica do trecho | Padrão `0` | `[OBS]` |
| `641` | **Vínculo da extremidade inicial (`521`)** | **`0`**=Rotulado, **`1`**=Semirrígido, **`2`**=Engastado (padrão) — validado em `V207` (`10 - Laje 1`) | `[OK]` |
| `642` | **Vínculo da extremidade final (`522`)** | **`0`**=Rotulado, **`1`**=Semirrígido, **`2`**=Engastado (padrão) — validado em `V207` (`10 - Laje 1`) | `[OK]` |
| `520 / Parede` | **Opcional:** bloco embutido `0 / ElementoParede` ... `7 / END Parede` | Ver subseção abaixo | `[OK]` |
| `643` | Deslocamento/parâmetro auxiliar | `0.000000` | `[TBD]` |
| `644`, `645` | **Offset global $(\Delta X_1, \Delta Y_1)$ do início do eixo** (`cm`) | Medido a partir de `(100, 101)` do nó `521` até a face inicial do apoio (inclui excentricidade + recorte na direção da barra!) | `[OK]` |
| `646`, `647` | **Offset global $(\Delta X_2, \Delta Y_2)$ do fim do eixo** (`cm`) | Medido a partir de `(100, 101)` do nó `522` até a face final do apoio | `[OK]` |
| `626` | **Tipo de seção da viga** | **`0`**=Retangular, **`1`**=Seção T (`620=bf`, `621=hf`), **`2`**=Seção L (`620=bf`, `621=hf`) | `[OK]` |
| `620`, `621` | **Largura `bf` e altura `hf` da mesa** (`cm`) | `0.0` em retangular; preenchidos em Seção T (`626=1`) e Seção L (`626=2`) | `[OK]` |
| `624` | **Largura `bw`** (`cm`) | Ex.: `15.0`, `20.0` | `[OK]` |
| `625` | **Altura `h`** (`cm`) | Ex.: `30.0`, `40.0`, `50.0` | `[OK]` |
| `607` | Ângulo de abertura | `1.570796` (90°) | `[OK]` |
| `655` | Alinhamento/face de referência da viga | `0`=Eixo/padrão, `1`=Face inferior/esquerda (`V11`, `V23`), `2`=Face superior/direita (`V6`) | `[OK]` |
| `652` | **Elevação do trecho / viga invertida** (`cm`) | `0.0` normal; positivo sobe a viga (ex.: "Obter elevação para viga invertida" em `h=40` com laje `h=10` grava `652 = 30.000000`) | `[OK]` |
| `653, 654, 656` | Parâmetros auxiliares do trecho | `0` | `[OBS]` |
| `805, 806` | **Redução na rigidez das extremidades (`521`, `522`)** | Fração decimal (`0.00`=0% engastado rígido, `0.25`=25% padrão pilar/semirrígido, `0.50`=50% customizado, `1.00`=100% rotulado) | `[OK]` |
| `816..825` | **Plastificação / continuidade de lajes no trecho** | `816`=flag plastificação (`0/1`), `817=1` (limites configurados), `818`=taxa mín. armadura (`0.003` = 0,3%), `819`=redistribuição máx. (`0.15` = 15%), `824`/`825`=momento plastif. dir./esq. | `[OK]` |
| `5133`, `5134` | `TExtremidadeTrecho` (início e fim) | `5130=0`, `5131=0.0`, `5132=1` *(não se altera ao mudar vínculo em `641`/`642`)* | `[OBS]` |

#### Sub-entidade `ElementoParede` (embutida via `520 / Parede` ... `7 / END Parede`) `[OK]`
- `3`: ID único da parede (compartilha sequência de IDs de `ENTITIES`).
- `240`: `CR-Vigas`.
- `100, 101`: Ponto inicial `(X1, Y1)` em `cm` (face do apoio inicial).
- `102, 103`: Ponto final `(X2, Y2)` em `cm` (face do apoio final).
- `700`: **Altura da parede** (`cm`, ex.: `270.0`).
- `701`: **Espessura da parede** (`cm`, ex.: `15.0`).
- `702`: **Peso específico** em **`kgf/cm³`** (ex.: `0.001292` = `1292 kgf/m³`). Carga linear bruta = `700 × 701 × 702 × 100` (`kgf/m`).
- `260=4`, `261=0.211800`, `250=Arial`, `251=0`, `4914=0`.
- **Aberturas (opcional, repetível — logo após `4914 / 0` e antes de `7 / END Parede`) `[OK]`:**
  ```text
  520
  Abertura
  690
  240.000000
  691
  120.000000
  520
  End Abertura
  ```
  - `690`: **Largura da abertura (`cm`)**.
  - `691`: **Altura da abertura (`cm`)**.
  - O Eberick reduz a carga linear da parede proporcionalmente à área descontada: $q_{\text{líq}} = q_{\text{bruta}} \cdot \left(1 - \frac{\sum L_{\text{ab}} \cdot H_{\text{ab}}}{L_{\text{trecho}} \cdot H_{\text{parede}}}\right)$.
- Encerra com `7 / END Parede`.

#### Nós Intermediários em Vigas (`ElementoNo`) para Trechos Sem Alvenaria `[OK]`
Quando apenas parte de um vão possui parede (e outra parte é uma passagem aberta sem alvenaria acima, como no encontro Hall/Quarto 2 na `V217`), divide-se o `ElementoTrecho` inserindo um `ElementoNo` no ponto de transição:
- Um trecho leva o bloco `520 / Parede ... 7 / END Parede` e o outro fica sem parede.
- A `ElementoViga` lista ambos os IDs em `523` na ordem sequencial; se houver lajes adjacentes, ambas as arestas (`523/671`) e o novo `ElementoNo` (`570`) devem constar no contorno da laje.

---

### 5.5 `ElementoViga` (em `SECTION / VIGAS`)

| Tag | Significado | Valores observados | Status |
|---|---|---|---|
| `660` | **Nome da viga** | `V1`, `V3`, `V4`, `V5`, `V6`, `V8`... | `[OK]` |
| `661` | Tipo/modelo viga | `0` | `[OBS]` |
| `662` | **Ambiente da viga** | `0`=Externo (`V1, V3`), `1`=Interno (`V4, V5, V6, V8`), `2`=Contato com solo *(confirmado em importação/reexportação)* | `[OK]` |
| `663` | Manter seção constante na viga | `1`=Marcado | `[OBS]` |
| `6301` | **Protensão na viga (`Adotar protensão`)** | **`-1`**=Sem protensão (padrão), **`1`**=Viga protendida (cabos na viga) *(quando `!= -1`, seguem-se `6202..6204`)* | `[OK]` |
| `6202..6204` | **Seções de projeto da protensão** *(só se `6301 != -1`)* | `6202`=`1` (Adotar configuração), `6203`=`3` (Nº mínimo de seções), `6204`=`20.0` (Espaçamento em `cm`) | `[OK]` |
| `523` | **ID(s) dos `ElementoTrecho`** (repetível!) | 1 ocorrência por vão, na ordem sequencial da viga (ex.: `V3` → `7, 12, 9`; `V5` → `13, 16`) | `[OK]` |
| `658` | Flag de modificador de rigidez / modelo alterado | `0`=Padrão, `1`=Alterado (ex.: `V2` com redutor `J`) | `[OBS]` |
| `657` | Parâmetro padrão | `30.000000` | `[OBS]` |
| `5400` | Sentinela não definido | `337000...` (`FLT_MAX`) | `[OBS]` |

---

### 5.6 `ElementoBarra` (Bordo Livre / Barra de Espessura 0)

Usada para fechar o contorno de lajes em bordas sem viga (bordo livre). **Não** gera `ElementoViga` em `SECTION / VIGAS`.

> **Regra estrutural de domínio:** Só é válido usar `ElementoBarra` (bordo livre) em bordas onde a laje não precisa desse apoio — por exemplo, em lajes maciças ou nas bordas **paralelas** às vigotas de lajes unidirecionais (pré-moldadas / treliçadas 1D). Vigotas nunca devem descarregar sobre um bordo livre.

Estrutura completa (`15` pares de tags) `[OK]`:
- `0 = ElementoBarra`, `3 = <ID>`, `240 = CR-Vigas`, `100 / 101` (pos. auxiliar ou `0, 0`),
- `521 = <ID apoio início>`, `522 = <ID apoio fim>`,
- `640 = 0`, `641 = 2`, `642 = 2`, `643 = 0.0`,
- `644, 645` = $(\Delta X_1, \Delta Y_1)$ global a partir do apoio `521` até a face de início da barra,
- `646, 647` = $(\Delta X_2, \Delta Y_2)$ global a partir do apoio `522` até a face de fim da barra,
- `5470 = 0`.

---

### 5.7 `ElementoLajeContornoComPilar`

| Tag | Significado | Valores observados | Status |
|---|---|---|---|
| `3` | ID único da laje | Sequencial | `[OK]` |
| `240`, `246` | Layers | `CR-Lajes`, `CR-Textos dos elementos` | `[OK]` |
| `523` + `671` | **Pares de arestas do contorno** (repetidos) | `523`=ID do `ElementoTrecho` ou `ElementoBarra`; **`671`** = vínculo do bordo: **`0`**=Bordo livre (barra, pontilhado), **`1`**=Apoiado em viga (traço-ponto), **`2`**=Engastado entre lajes adjacentes (gravado em **ambas** as lajes vizinhas no trecho compartilhado, linha contínua simples), **`3`**=Engastado na viga / em balanço (com torção na viga, linha contínua dupla — ex.: `LE2` em `V221`) | `[OK]` |
| `670` | **Nome da laje** | `L1`, `L201`, `LE2` (patamar de escada) | `[OK]` |
| `524` | **Nome da escada pai** *(opcional — só em patamares de escada, logo após `670`)* | `E1` (em `LE2` no nível intermediário) | `[OK]` |
| `672` | **Espessura total $h$** (`cm`) | `10.0`/`12.0` (Maciça/Treliç.), `13.0` (Pré-mold./Vigota prot.), `15.0` (Nervurada) | `[OK]` |
| `673` | **Tipo de laje** | `1`=Nervurada, `2`=Pré-moldada, `3`=Maciça, `4`=Treliçada 1D, **`5`**=Treliçada 2D, **`10`**=Vigota protendida *(bloco `4943=1` + tabela `4940..4947` + `4930..4938`)* | `[OK]` |
| `430..441` | Definição da treliça (inline) | `430`=`TR 08844`, `431`=`8.0` (altura), `432`=`8.0`, `433..441` geometria/peso | `[OK]` |
| `674` | **Carga acidental** (`kgf/cm²`) | `0.020000` (`200 kgf/m²`), `0.010000` (`100 kgf/m²`) | `[OK]` |
| `675` | **Carga de revestimento** (`kgf/cm²`) | `0.005000` (`50 kgf/m²`), `0.015000` (`150 kgf/m²`) | `[OK]` |
| `677` | `ec` — espessura da capa (`cm`) | `5.0` | `[OK]` |
| `678` | `ee` — altura do enchimento (`cm`) | `7.0`, `8.0`, `10.0` (note: $h = ec + ee$ nas nervuradas/pré-moldadas/treliçadas) | `[OK]` |
| `679`, `680` | `enx`, `eny` — largura das nervuras (`cm`) | `9.0`, `9.0` | `[OK]` |
| `681`, `682` | Dimensão / intereixo do bloco X, Y (`cm`) | `40, 40` (Maciça); `30, 0` (Pré-mold./Treliç. 1D `B8/30/125`); `38, 30` (Nervurada `B10/15/19`) | `[OK]` |
| `684` | **Direção principal / vigotas** (`rad`) | `1.570796326795` ($\pi/2$ = 90°, vertical) | `[OK]` |
| `687` | **Elevação / rebaixo da laje** (`cm`) | `0.0` padrão; negativo rebaixa a laje (ex.: `-15.000000`) | `[OK]` |
| `667` | **Ambiente da laje** | `0`=Externo (`L1..L1_1_1`, `L201..L211`), `1`=Interno *(observado em `LE2` `[OBS]`)*, `8`=Contato com solo (`L1_1_1_1`) | `[OK]` |
| `4903,4904,4905` | Sapata da treliça | `4903`=`1` (Repetições), `4904`=`12.0` (Largura sapata), `4905`=`2.0` (Altura sapata) | `[OK]` |
| `4908` | Vão de referência na direção principal (`cm`) | Recalculado pelo Eberick a partir da geometria real da laje (ex.: `65.0` em `L206`, `410.0` em `L202`, `97.51` em `LE2`) | `[OBS]` |
| `4910,4911,4912` | Catálogo de enchimento *(omitidos em Maciça)* | `4910`=Tipo (`Pré-moldada`/`Treliçada 1D`/`Nervurada`), `4911`=Enchimento (`EPS Unidirecional`/`Tijolo cerâmico`), `4912`=Dimensão (`B8/30/125`/`B10/15/19`) | `[OK]` |
| `560..567` | **4 polígonos fechados de contorno** | Cada vértice é um trio `568` (X), `569` (Y), `579` (flag/bulge=`0`). Representam os contornos interno/eixo/externo descontando pilares e vigas | `[OK]` |
| `571` + `570` | **Lista de IDs dos elementos do contorno** | `571=1` seguido de N tags `570` com todos os IDs dos pilares + trechos/barras do perímetro (ex.: 8 IDs) | `[OK]` |

---

### 5.8 Cargas Livres sobre Lajes (`ENTITIES` top-level) `[OK]`

1. **Carga Linear Livre sobre Laje (`0 / ElementoParede` top-level em `ENTITIES`):**
   - Diferente da parede embutida em viga (`520 / Parede`), quando lançada diretamente sobre laje (`MODELO → Cargas → Linear`), aparece como entidade independente no layer `240 = CR-Paredes`:
   - `3`=ID, `240=CR-Paredes`, `100/101`=(X1,Y1), `102/103`=(X2,Y2), pares opcionais `762/763` (grupo `G2/S/Q/A/AS` + valor em `kgf/cm`), `700/701/702` (parede de alvenaria, se marcada), `261/250/251`, `4914=0`.
2. **Carga por Área sobre Laje (`0 / TElementoCargaArea` em `ENTITIES`):**
   - `3`=ID, `240=CR-Paredes`, `100/101`=(1º vértice do polígono), seguidos de pares repetidos `102/103` até fechar no 1º vértice, `400=1`, `762`=`G2/S/Q/A/AS` (ex.: `A`=Água), `763`=valor em **`kgf/cm²`** (`900 kgf/m²` → `0.090000`), `261/250`, `640=3`.

---

### 5.9 Paredes Estruturais / Contenção (`ElementoParedeEstrut` + `SECTION / PAREDES`) e Muros (`TElementoMuro`) `[OK]`

1. **Parede de Contenção / Estrutural (`ElementoParedeEstrut` + `SECTION / PAREDES`):**
   - Em `ENTITIES`: `0 / ElementoParedeEstrut` liga dois `ElementoNo` (`521`, `522`), herda a estrutura base de `ElementoTrecho` (`624`=espessura em `cm`, `625=0`, `5133/5134`, `816..825`), acrescenta `526 = Contenções`, parâmetros geotécnicos/empuxo `4700..4717` e marcadores de abertura `6450: FUROSPAREDE` / `6451: ENDFUROSPAREDE`.
   - Em **`SECTION / PAREDES`**: agrupa os trechos em paredes nomeadas:
     ```text
     8
     1
     0
     TElementoParede
     784
     PAR1
     523
     40
     ```
2. **Muro de Arrimo (`0 / TElementoMuro` em `ENTITIES`):**
   - Layer `240 = CR-Muros`, `246 = CR-Textos dos elementos`, linha de base `(100,101) → (102,103)`, `4761` = nome (`M1`), `4750..4762` = geometria do muro e base/sapata (`4750`=altura `500 cm`, `4755..4760`=espessuras e abas), `4700..4717` = parâmetros geotécnicos do solo/empuxo.

---

### 5.10 `TElementoCaboProtensao` (Cabos de Protensão em `ENTITIES`) `[OK]`

Validado com `teste_04_protensao.crq` (`CP1` com 3 trechos e `CP2` com 5 trechos) e `teste_05_protensao.crq` (variação de nº de cordoalhas, força, extremidade ativa, orientação das ancoragens e agrupamento).

#### Cabeçalho e Propriedades Gerais
| Tag | Significado | Valores observados | Status |
|---|---|---|---|
| `3` | ID único do cabo | Sequencial em `ENTITIES` | `[OK]` |
| `240`, `246` | Layers | `CR-Cabos de protensão`, `CR-Textos dos elementos` | `[OK]` |
| `100`, `101` | Ponto inicial do cabo em **unidades de desenho** | `cm × DADOS_BASE.22` (na escala `1:50`, `cm × 0.02`, ou seja, `cm ÷ 50`!) | `[OK]` |
| `6150` | **Nome do cabo** | `CP1`, `CP2` | `[OK]` |
| `6154` | **Número de cordoalhas** | `1` (`teste_04`) → `4` (`teste_05`) | `[OK]` |
| `261, 250, 251` | Texto | `0.211800`, `Arial`, `0` | `[OK]` |
| `6155` | **Força por cordoalha (`kgf`)** | `15000.0` (`15 tf`) → `12000.0` (`12 tf`) | `[OK]` |
| `6156` | **Extremidade de aplicação (ativa)** | `0`=Início `[OBS]`, **`1`**=Fim (`teste_04`), **`2`**=Início e Fim (`teste_05`) | `[OK]` |

#### Sub-bloco 1: Geometria em Planta (`8 / POLIGONOCABOPROTENSAO` ... `7 / ENDPOLIGONOCABOPROTENSAO`)
- `0 / Poligonal`, `3 / <ID próprio>`, `240 / 0`.
- `100, 101`: nó inicial em **unidades de desenho** (`cm × escala`, ex. `× 0.02`).
- `102, 103` (repetidos `N` vezes para um cabo de `N` trechos): cada nó intermediário + nó final (`N+1` vértices no total: `CP1` = 4 vértices/3 trechos; `CP2` = 6 vértices/5 trechos).
- `400 / 0` (poligonal aberta), seguido de `7 / ENDPOLIGONOCABOPROTENSAO`.

#### Sub-bloco 2: Perfil Vertical (`6161 / PERFISCABOPROTENSAO` ... `6162 / ENDPERFISCABOPROTENSAO`)
Repete **1 bloco `6259 / PERFILTRECHOCABOPROTENSAO` ... `6260 / ENDPERFILTRECHOCABOPROTENSAO` por trecho** (`N` blocos):
- **`6250` — Tipo de perfil do trecho `[OK]`:** **`0`**=Parábola, **`1`**=Linear, **`2`**=Semiparábola.
- **`6251`, `6252`:** abscissas inicial e final acumuladas do trecho ao longo do cabo em **`cm` reais** (ex.: `CP2`: `0→50`, `50→150`, `150→300`, `300→400`, `400→493.62`).
- **3 pontos de controle de excentricidade:** `6261 / ..._E1`, `6262 / ..._E2`, `6263 / ..._E3`, cada qual envolvendo `6356 / EXCENTRICIDADECABOPROTENSAO` ... `6357 / ENDEXCENTRICIDADECABOPROTENSAO`:
  - `6350`: **Cota vertical do CG do cabo (`cm`) medida a partir do TOPO da viga** (`0` no topo, negativo para baixo; já inclui o raio/CG das cordoalhas — ex.: viga `h=60`, fundo `3 cm` com 1 cordoalha Ø12,7 mm → `-(60 - 3 - 0,635) = -56.365`; com 4 cordoalhas agrupadas em 2 camadas → `-(60 - 3 - 1,270) = -55.730`; no CG → `-30.000`; no topo `3 cm` → `-3.635`).
  - `6351`: **Comprimento relativo `L1`, `L2`, `L3`** em fração decimal (`10%` → `0.100000`, `50%` → `0.500000`, `0.0` quando desabilitado em Linear/Semiparábola).
  - `6352`: **Distância nominal informada na UI (`cm`)** em relação à referência `6353` (ex.: `0.0` no CG, `3.0` no Topo/Fundo).
  - `6353`: **Referência da distância `[OK]`:** **`0`**=Topo, **`1`**=Centro Geométrico, **`2`**=Fundo.
  - `6354`: Altura `h` da seção da viga (`cm`, ex.: `60.0`).
  - `6355`: Elevação da viga (`cm`, ex.: `0.0`).
  - `6358`: Posição do CG da seção a partir do topo (`cm`, ex.: `30.0`).

#### Rodapé (`6163..6167`) e Ressalva de Exportação `[OK]`
- `6163=1` (flag *Perfil vertical do cabo* `[OBS]`), `6164=1`, `6165=50.0` (comprimento de referência `cm` `[OBS]`), `6166=0`, `6167=0`.
- **Importante (confirmado pelo diff `teste_04` vs `teste_05`):** as opções **`Orientação das ancoragens`** (Vertical/Horizontal) e **`Agrupar cordoalhas`** **NÃO** possuem tags próprias exportadas no `.crq` — todos os campos `6163..6167` permaneceram idênticos. O único reflexo no `.crq` é o recálculo da cota real do CG do feixe de cordoalhas em `6350` (`-56.365 → -55.730 cm`).

---

## 6. Escadas, Níveis Intermediários e Diretrizes do Projeto

### 6.1 Escadas e Subníveis Intermediários no `.crq` `[OK — CONFIRMADO COM CROQUIS 06 e 09]`
Testado com a escada `E1` em "U" (lances inclinados `LE1` e `LE3` + patamar `LE2`) entre Baldrame (`0`), nível intermediário (`150`) e Laje 1 (`300`), exportando tanto os pavimentos principais (`06.1`, `06.2`, `09 - Laje 01`) quanto o próprio nível intermediário (`09 - nível intermediário`):

1. **O que É exportado no `.crq` do nível intermediário (`09 - Croqui do nível intermediário.crq`):**
   - **Todos os pilares da prumada** (`ElementoPilar` `P1..P23`) que atravessam o nível.
   - **A viga de apoio do patamar** (`ElementoTrecho` + `ElementoViga`, ex.: `V221` entre `P2` e `P3`, com `ElementoParede` embutida).
   - **Os nós de bordo (`ElementoNo`)** na borda frontal do patamar delimitando as larguras dos lances e o vão central entre lances (ex.: `4` nós em `Y=-105`: `X=15`, `105`, `115`, `205` — dois lances de `90 cm` e vão de `10 cm`). Não possuem tags especiais: são `ElementoNo` comuns.
   - **As barras de espessura zero (`ElementoBarra`)** fechando o perímetro livre do patamar (ex.: `5` barras: laterais saindo das faces de `P2`/`P3` com offsets `644..647`, mais `3` segmentos frontais entre os `4` nós).
   - **A laje do patamar (`ElementoLajeContornoComPilar`)**: exportada como uma laje maciça comum (`670 = LE2`, `672 = 10.0`, `673 = 3`, `674 = 0.025`, `675 = 0.005`, `667 = 1`), apoiada (`671=1`) apenas na viga `V221` e com bordos livres (`671=0`) nas `5` `ElementoBarra`, porém carregando a **tag adicional `524 = E1`** (logo após `670`) que a associa ao elemento escada `E1`.
2. **O que NÃO é exportado em NENHUM `.crq` (nem no pavimento principal, nem no nível intermediário):**
   - **Os lances inclinados (`LE1`, `LE3`) e parâmetros geométricos da escada** (piso `30 cm`, espelho `18,75 cm`, inclinação, vínculos entre níveis).
   - **Evidência direta pela discrepância do contador `tag 8` de `ENTITIES`:**
     - `09 - nível intermediário`: `tag 8 = 37`, mas apenas **`34`** entidades serializadas (`23` pilares + `1` trecho + `4` nós + `5` barras + `1` laje `LE2` → `3` objetos omitidos em memória).
     - `09 - Laje 01`: `tag 8 = 103`, mas apenas **`98`** entidades serializadas (`23` pilares + `14` nós + `50` trechos + `11` lajes → `5` objetos omitidos).
3. **O que aparece nos pavimentos principais (Baldrame e Laje 1):**
   - Apenas o **`ElementoNo` comum** inserido na viga de chegada/saída do lance para marcar a largura do lance (ex.: nó em `(105, -322.49)` no Baldrame para `LE3`; nó `id=49` em `(115, -322.49)` na Laje 1 dividindo `V205` para chegada de `LE1`). Nenhuma tag `524`, barra ou entidade de escada aparece na Laje 1.
4. **Fluxo recomendado:** gerar os croquis com o vão da escada aberto (sem laje) e lançar a escada `E1` + subnível intermediário diretamente no Eberick (ou, se desejar pré-lançar a viga de apoio e o patamar no nível intermediário, lembrar que os lances inclinados `LE1`/`LE3` ainda precisarão ser lançados no Eberick). Lembrar de reduzir a carga de parede na viga inferior do fundo da escada (`VB1`), pois a viga do patamar intermediário (`V221`) passa a suportar a metade superior do pano de alvenaria.

### 6.2 Convenção de Nomenclatura e Diretrizes Construtivas do Projeto
- **Alturas de vigas (`625`):** *sugestão prática (não obrigatória)* — adotar múltiplos de `10 cm` (`30, 40, 50, 60 cm`) facilita o aproveitamento de tábuas comerciais de forma (`20, 30, 40 cm`), mas alturas intermediárias podem ser utilizadas livremente conforme necessidade do projeto.
- **Lajes em balanço (regra essencial):** toda laje em balanço deve ser engastada na viga de contorno (`671 = 3`) ou na laje adjacente do pavimento interno (`671 = 2` em ambas as lajes), desde que a laje interna possa receber o engaste estruturalmente (não é possível engastar em laje unidirecional com vigotas no sentido transversal ao balanço).
- **Pilares:** `P1, P2, ...` (numeração contínua na prumada em todos os pavimentos, cima → baixo, esquerda → direita).
- **Vigas:**
  - 1º pavimento (Baldrame, nível `0`): **`VB1, VB2, VB3, ...`**
  - 2º pavimento (Laje 1, nível `300`): **`V201, V202, V203, ...`**
  - 3º pavimento (Laje 2, nível `600`): **`V301, V302, V303, ...`**
  - 4º pavimento (Cobertura / Reservatório, nível `800`): **`V401, V402, ...`**
- **Lajes:** mesmo esquema por pavimento com prefixo `L` (**`L201, L202, ...`** na Laje 1; **`L301, ...`** na Laje 2; **`L401, ...`** na Cobertura).
- **Escadas (`LE` = Lance de Escada, incluindo patamar):**
  - Numeração em **sentido descendente** (lance superior → patamar → lance inferior): **`LE1, LE2, LE3`** quando há escada em apenas um lance entre pavimentos.
  - Se houver escadas em múltiplos pavimentos, aplicar o prefixo do pavimento superior da escada: **`LE201, LE202, LE203`** (na Laje 1), etc.
  - Se houver mais de uma escada no mesmo pavimento, dar sequência na numeração: **`LE4, LE5, LE6`** (ou **`LE204, LE205, LE206`**).

---

## 7. Validação de Geração Programática & Backlog

### Já Validado em Importação Real no Eberick `[OK]`
- **Geração 100% do zero (cabeçalho mínimo de 77 linhas, `0` layers em `TABLE / LAYER` e `10 = AltoQi Eberick`)** — sem precisar copiar nenhum `.crq` de referência! Validado com `ElPilarFundacao`, `ElementoPilar`, `ElementoNo`, `ElementoTrecho` (com `ElementoParede` + `Abertura` e `762/763` de carga extra `G2/S/Q/A/AS`), `ElementoViga` (`662=0/1/2`) e `ElementoLajeContornoComPilar` (lajes maciças com polígonos `560..566`).
- O Eberick recalcula automaticamente:
  - o contador `8` de `ENTITIES` (para a contagem de entidades top-level);
  - os consolos `5050` dos pilares;
  - os recortes detalhados de pilares nos 4 polígonos `560..566` das lajes a partir das arestas `523` e da semente `556/557`.

### Backlog Residual (Casos Específicos / Avançados)
1. **Lajes:** direção de vigotas `0°`/`45°` (`684`), tipo Alveolar (`673`), confirmação de `667 = 1` em laje interna comum (fora de escada) e aberturas/furos internos em lajes.
2. **Vigas / Pilares avançados:** furos em vigas, cargas concentradas (`MODELO → Cargas → Concentrada`), bloco de 3/4 estacas (`638` para `3 TRI` / `4`), núcleo rígido e módulo de alvenaria estrutural (`SECTION / PAREDESALVENARIA`).

