# AltoQi Eberick Agent (`eberick-agent`)

> **CLI + Servidor MCP + Analisador IFC + Skills de Engenharia `.crq`** para automatizar o lançamento e a operação do **AltoQi Eberick** com agentes de IA (Google Antigravity, Claude Code, Cursor, Windsurf, VS Code ou terminal puro).

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-green.svg)](https://www.python.org/)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6.svg)](#requisitos)

> *Projeto independente e open-source da comunidade de engenharia estrutural. Não é afiliado nem endossado pela AltoQi.*

---

## O que este projeto faz

1. **Extração inteligente de arquivos `.ifc` (Offline via IfcOpenShell + ezdxf):**
   - Lê níveis de pavimentos (`m` e `cm`), pés-direitos e contagem de elementos (`ifc storeys`, `ifc inspect`).
   - Extrai paredes (eixos, contornos 2D, espessuras, alturas, camadas de material, cargas lineares estimadas e aberturas de portas/janelas), lajes (contornos + furos + espessuras), vigas, pilares, escadas e ambientes (`ifc elements`).
   - Gera plantas baixas 2D limpas em **DXF R2007** (compatível 1:1 em `cm` com o Eberick) e prévias em **PNG** (`ifc plan`).
2. **Automação completa do AltoQi Eberick (CLI & Servidor MCP via PyWinAuto UIA + Win32):**
   - **Projetos e Pavimentos:** criação de nova edificação (`project new`), listagem/edição de alturas e níveis (`floors list/add/edit`), níveis intermediários (`floors intermediate`), cópia e importação/exportação de croquis (`floors import-crq/export-crq`).
   - **BIM / IFC no Eberick:** vinculação (`ifc link`), alinhamento à estrutura já lançada em X/Y/Z e rotação por deslocamento direto ou 1/2 pontos de referência (`ifc align`), geração nativa de plantas de referência 2D com filtro de grupos em *Elementos 3D* (`ifc cut-plane`), opções e exportação (`ifc options/export`).
   - **Janela `Desenho`:** abertura e importação de plantas DWG/DXF em escala exata 1:1 cm sob a estrutura (`desenho open/import-dxf/origin/from-ifc`).
   - **Escadas, Rampas, Elementos Inclinados e Níveis CAD:** lançamento completo de escadas (`stair launch` para **`Fundo plano`**, **`Plissada`** e **`Rampa`**, mais `stair landing`), rampas estruturais independentes (`ramp launch` nos 13 tipos de laje), vigas/barras inclinadas (`inclined beam/bar`), **verticalidade de pilares** (`inclined pillar-verticality` para `Automático`/`Vertical`/`Inclinado` + `align-pillar` `alincl`), **auditoria geométrica de apoios viga-pilar** (`crq check-supports` / `cad check-supports` detectando eixos fora da face do "nó grande" e mini-trechos de alto cisalhamento) e **controle de níveis/isolamento/perfis CAD** (`cad layers profile|isolate|hide|list|set`), além de consulta offline a **9.764+ controles mapeados** (`schema search/show`) e `Configurações` (`config list/read/write/audit`).
3. **Skills de geração `.crq` para agentes de IA:**
   - Especificação técnica completa e roteiro autocontido (`skills/eberick-crq/SKILL.md`) para gerar croquis `.crq` importáveis (cabeçalho mínimo com 0 layers, proteção contra `Erro L24`, engastes em balanços, cargas e aberturas).
   - Exemplo sintético completo em `examples/exemplo_completo_sintetico.crq` contendo pilar de fundação, bloco, sapata, pilares comuns, vigas com parede/janela e carga extra, barras de bordo livre, laje maciça, treliçada 1D, pré-moldada e laje em balanço engastada.

---

## Fluxo de Trabalho Ideal (IFC → CRQ → Eberick)

```text
[1] Inicializar edificação + vincular IFC + extrair níveis e plantas dos pavimentos
       │  eberick-cli ifc storeys modelo.ifc
       │  eberick-cli project new "Minha Obra" --floor ... --apply
       │  eberick-cli ifc link modelo.ifc  (+ ifc align se estrutura pré-existente)
       │  eberick-cli ifc cut-plane --group Parede --group Laje --group Porta --group Janela --apply
       ▼
[2] Definir subníveis (ex.: patamares intermediários de escadas)
       │  eberick-cli floors intermediate "Laje 1" --height 150 --apply
       ▼
[3] Gerar os croquis .crq para todos os níveis e subníveis a partir do IFC
       │  (usando a skill eberick-crq + dados geométricos de `ifc elements`)
       ▼
[4] Importar cada .crq em seu pavimento/subnível e lançar elementos inclinados (escadas)
       │  eberick-cli floors import-crq "Térreo" terreo.crq
       │  eberick-cli stair launch ...
```

---

## Instalação Rápida

### Requisitos
- **Windows 10/11** com **Python 3.10+**
- **AltoQi Eberick** instalado (testado na versão **2026-09 Infinity**).
- **Atenção (UIPI do Windows):** execute o terminal/cliente MCP no mesmo nível de privilégio do Eberick (usuário normal ou ambos como Administrador).

### 1. Instalar o pacote Python (`eberick-cli` e `eberick-mcp`)
```powershell
pip install git+https://github.com/lomexicano/eberick-agent.git
```
*(Ou, para desenvolvimento local: `git clone ... && cd eberick-agent && pip install -e .`)*

### 2. Instalar como Plugin no Google Antigravity (MCP + Skills + Rules em 1 comando)
```powershell
agy plugin install https://github.com/lomexicano/eberick-agent
```

### 3. Usar o servidor MCP em outros clientes (Claude Desktop, Claude Code, Cursor, VS Code)
Adicione ao seu arquivo de configuração MCP:
```json
{
  "mcpServers": {
    "eberick": {
      "command": "eberick-mcp",
      "args": []
    }
  }
}
```

---

## Exemplos de Comandos CLI

```powershell
# --- OFFLINE (não precisa do Eberick aberto) ---
eberick-cli ifc storeys "arquitetura.ifc"
eberick-cli --json ifc elements "arquitetura.ifc" --storey "Térreo" --type walls --min-wall-thickness 7
eberick-cli --json ifc plan "arquitetura.ifc" --storey "Térreo" --out-dxf "planta_terreo.dxf" --out-png "planta_terreo.png"
eberick-cli presize --ifc "arquitetura.ifc" --mode frame --target-span 400 --out-crq-dir "saida_crq"
eberick-cli presize --dxf "planta_terreo.dxf" --mode ratio --beam-ratio 12 --target-span 500
eberick-cli crq beams "examples\exemplo_completo_sintetico.crq"
eberick-cli crq check-supports "examples\exemplo_completo_sintetico.crq"
eberick-cli schema search escada

# --- ONLINE (com o Eberick aberto) ---
eberick-cli --json status
eberick-cli --json project new "Edificio Exemplo" --floor "Baldrame:150:1" --floor "Térreo:306:1" --floor "Cobertura:275:1" --apply
eberick-cli --json ifc link "arquitetura.ifc"
eberick-cli --json ifc align --from-ifc 400,100,0 --to-struct 0,0,0 --apply
eberick-cli --json ifc cut-plane --group "Parede" --group "Laje" --group "Porta" --group "Janela" --group "Viga" --apply
eberick-cli --json desenho import-dxf "Baldrame" "planta_terreo.dxf" --scale-mode auto --orig-scale 1:1 --orig-unit Centímetros
eberick-cli --json floors import-crq "Baldrame" "examples\exemplo_completo_sintetico.crq"
eberick-cli stair launch --floor-top "Laje 1" --floor-base "Baldrame" --stair E1 --tipo "Plissada" --espessura 12 --apoio 200,0 --lat1 0,-150 --lat2 350,-150 --base 200,-300
eberick-cli ramp launch --floor-top "Laje 1" --floor-base "Baldrame" --tipo "Maciça" --espessura 15 --acidental 300 --revestimento 100 --apoio 200,0 --lat1 0,-150 --lat2 350,-150 --base 200,-300 --apply
eberick-cli inclined beam --floor-top "Laje 1" --floor-base "Baldrame" --from-node P1 --to-node P4 --bw 15 --h 40 --apply
eberick-cli inclined bar --floor-top "Laje 1" --floor-base "Baldrame" --from-node P2 --to-node P5 --width 0 --apply
eberick-cli inclined pillar-verticality --floor "Laje 1" --name P4 --verticality Vertical --apply
eberick-cli cad check-supports --floor "Laje 1"
eberick-cli cad layers isolate --floor "Laje 1" --name V2 --apply
eberick-cli cad layers profile Geral --apply
eberick-cli cad layers list --floor "Laje 1"
eberick-cli floors list
eberick-cli elements find --floor "Laje 1" --regex "^V1[0-9]$" --type viga
eberick-cli --json elements get V7 --floor "Laje 1" --fields geometria,barras,flecha_diferida_max,flecha_total_max,erro
eberick-cli cad locate --floor "Laje 1" --name V7,P14,L11
eberick-cli cad send "linha" --floor "Laje 1" --expect "primeiro ponto"
eberick-cli cad measure --floor "Laje 1" --point 0,0 --point 300,400
eberick-cli cad copy-data --floor "Laje 1" --from L1 --props "geometria,grupo de carga" --to L2,L3 --apply
eberick-cli cad fixity viga --floor "Laje 1" --name V2 --mode semirrigido --node P2 --apply
eberick-cli cad foundation-links --floor "Baldrame" --name P1,P2 --type Engastado --apply
eberick-cli cad beam-to-bar --floor "Laje 1" --name V7 --apply
eberick-cli cad pillar-to-node --floor "Laje 1" --name P5 --apply
eberick-cli cad convert-pillar --floor "Baldrame" --name P5 --to pilar_fundacao --apply
eberick-cli cad opening furo_viga --floor "Laje 1" --beam V2 --shape Circular --b 10 --dist-top 10 --apply
eberick-cli cad cut projeto --floor "Laje 1" --label A --p1 -400,-100 --p2 400,-100 --limit 0,100 --apply
eberick-cli cad renumber --floor "Laje 1" --scope pavimento --tolerance 50 --apply
eberick-cli cad draw linha --floor "Laje 1" --point 0,0 --point 300,0 --apply
eberick-cli cad line-tool offset --floor "Laje 1" --ref 150,0 --side 150,50 --dist 15 --apply
eberick-cli cad dim --floor "Laje 1" --p1 0,0 --p2 300,0 --pos 150,-40 --orientation horizontal --apply
eberick-cli --json elements get P14 --floor "Laje 1" --fields geometria,esforco_max,taxa_armadura,barras,bitolas
eberick-cli --json analyze process --preset completo --diagnostico --apply
eberick-cli analyze errors
eberick-cli analyze report "caminho\do\projeto" --include-errors --out-md "relatorio_executivo.md"
eberick-cli analyze deflections --out-md "tabela_deslocamentos.md"
eberick-cli analyze elements --project-dir "caminho\do\projeto" --out-md "relatorio_elementos.md"
eberick-cli config list
eberick-cli config read materiais --path elementos.vigas.bitolas
eberick-cli config read materiais --path barras
eberick-cli config read materiais --include-subdialogs
eberick-cli config write materiais --set "aplicacao.escopo=Projeto inteiro" --set elementos.vigas.concreto=C-25 --set elementos.vigas.bitolas.longitudinais_mm=8.0,10.0,12.5,16.0 --apply
eberick-cli config audit --out-md "auditoria_config.md" --out-json "auditoria_config.json"
eberick-cli optimize plan --project-dir "caminho\do\projeto" --out-md "plano_otimizacao.md"
eberick-cli optimize evaluate viga V6 --floor "Laje 1" --passo-altura 5 --acrescimos-altura 3 --reducoes-altura 1 --project-dir "caminho\do\projeto" --apply
eberick-cli optimize evaluate pilar P14 --pavimento-pilar "Laje 1" --otimizar-largura --passo-largura 2 --project-dir "caminho\do\projeto" --apply
eberick-cli optimize edit-section viga V7 --floor "Laje 1" --bw 15 --h 45 --apply
eberick-cli optimize set-rebar viga V6 --floor "Laje 1" --target positiva --value "2 ø 10.0" --apply
eberick-cli optimize run --project-dir "caminho\do\projeto" --ids A1,A2 --reprocess-preset completo --apply
```

### Segurança integrada
- **Dry-run por padrão:** comandos que alteram o projeto ou configurações exigem `--apply` (`apply=True` no MCP).
- **EmergencyStop:** pressione **`Ctrl+Shift+Q`**, **`Ctrl+C`** ou mova o cursor para o canto superior esquerdo **`(0, 0)`** para abortar instantaneamente qualquer automação.

---

## Roadmap / TO-DO (Próximas Etapas)

- [x] **Motor de pré-dimensionamento e otimização geométrica (pré-CRQ):** suporte a entrada por `.ifc`, `.dxf` ou `.json`, escolha de vão usual entre pilares (`3, 4, 5, 6 m`), modo rápido por relações geométricas (`1/10`, `1/12`) e modo analítico com pórtico/esforços diretos (ELU/ELS NBR 6118) + exportação direta para `.crq`.
- [x] **Processamento estrutural automatizado:** disparo configurável e monitoramento de `Análise → Processar` (ELU, ELS-DEF flechas fissuradas, ELS-VE dinâmica) com leitura de `Resultados` e `Avisos` (`eberick-cli analyze process`).
- [x] **Extração de avisos, erros (ELU) e flechas (ELS) + Relatório executivo inicial:** leitura da árvore completa de `Dimensionamento dos elementos` (`Erro Dxx` / `Axx` via `analyze errors`), parser de `Diagnostico_estrutura.html` e `Mensagens_da_analise.html` (flechas NBR 6118, Gama-Z, consumo de materiais) e geração de relatório Markdown (`analyze report`).
- [x] **Elementos inclinados, verticalidade de pilares, auditoria de apoios e níveis CAD (75 ferramentas MCP):** lances de escada (`Fundo plano`, `Plissada`, `Rampa`) + patamares (`stair`), rampas estruturais nos 13 tipos de laje (`ramp launch`), vigas/barras inclinadas (`inclined beam/bar`), controle de **Verticalidade** de pilares (`Automático`/`Vertical`/`Inclinado`, tag `.crq` `527` + `inclined pillar-verticality` + `align-pillar` `alincl`), **auditoria geométrica de apoios de vigas em pilares/fundações** (`crq check-supports` / `cad check-supports` para detectar quase-apoios fora da face e mini-trechos de cisalhamento) e **controle de níveis, isolamento e perfis CAD** (`cad layers profile|isolate|hide|list|set` na guia `Desenho`), todos com dry-run por padrão (`--apply`).
- [x] **Camada semântica hierárquica de Configurações + Auditoria Normativa (`config list/read/write/audit`):** leitura e edição via caminhos pontuados legíveis em todas as 41 janelas (`materiais`, `analise`, `acoes`, `vento`, `els`, `dimensionamento`, `detalhamento`, `incendio`, `sismo`, `Desenho/*`, `Sistema/*`), incluindo subdiálogos *owner-drawn* de **`Bitolas...`** (longitudinais, transversais e consolos de todos os 11 elementos via `LB_GETSEL`/`LB_SETSEL`), `Etapas construtivas`, `Fluência`, `Barras` (leitura zero-click com WinRT OCR em ~12 s) e `Detalhes/Corrigir`, além de auditoria normativa automática read-only (`config audit`) frente à **NBR 6118:2023 / NBR 6123**.
- [x] **Suíte CAD completa, localizador no croqui e barra de comandos interativa (60 ferramentas MCP):** leitura do prompt CAD (`cad prompt`), envio livre de comandos/coordenadas com validação (`cad send` / `cad run`), localizador geométrico exato (`cad locate`), medição ao vivo (`cad measure` [`medir`]), **Copiar dados** (`cad copy-data` [`cpdados`] com seleção dinâmica de propriedades e aplicação em elementos ou pavimentos inteiros), vínculos completos (`cad fixity` [`rotviga`/`semirrigido`/`engviga`/`rotpilar`/`engpilar`], `cad beam-links` [`vinculos`/`engtodasvigas`/`rottodasvigas`], `cad foundation-links` [`atribvinc`/`engfund`/`libfund` com molas 6-DOF], `cad slab-fixity` [`englaje`/`liblaje`/`engasteredist`/`englajeviga`/`todasleng`/`todasllib`]), edição estrutural (`delete`, `beam-to-bar`, `pillar-to-node`, `convert-pillar`, `remove-stack`, `add-beam-span`, `divide-beam`, `unify-beams`, `rotate-pillar`, `node` [`no`/`elimno`/`unirno`/`reposicionar`], `fix-section` [`fixarsec`/`fixviga`/`fixtrecho`], `opening` [`vazio`/`furoretlaje`/`furocirlaje`/`furoviga`/`remfuros`], `camber` [`cf`], `load` [`linear`/`cargaconc`/`cargaarea`/`remcarga`], `cut` [`corte`/`corteforma`/`remcorteforma`/`rencorte`], `renumber` [`rentodos`], `move-text` [`postextopilar`/`posnome`], `check` [`veriflan`/`verifprox`/`verifprum`], `undo`) e desenho 2D/ferramentas (`draw` [`linha`/`poligonal`/`retangulo`/`circulo`/`arco`/`barra`/`brigida`], `text`, `dim`, `line-tool` [`estender`/`ajustar`/`offset`/`cortar`/`unir`], `transform` [`mover`/`copiar`/`rotacionar`/`espelhar`/`alinhoriz`/`alinvert`]), todos com dry-run por padrão!
- [x] **Busca e consulta direcionada de elementos (rodados ou não):** `floors list` enriquecido com subníveis intermediários e status de processamento; `elements find` (por nome, `--regex`, `--type`, pavimento/subnível ou `.crq` offline) e `elements get` (leitura seletiva por `--fields`: `geometria`, `cargas`, `barras`, `bitolas`, `taxa_armadura`, `esforco_max`, `flecha_imediata_max`, `flecha_diferida_max`, `flecha_total_max`, `erro`), disponíveis via CLI e MCP (`eberick_elements_find`, `eberick_elements_get`).
- [x] **Extração detalhada de esforços, taxas de armadura, nº de barras, deslocamentos (`Alt+X` + `GDWG`) e bitolas permitidas por elemento:** leitura ao vivo com rolagem automática (>13 elementos) e travas de aba/visão em `Pilares em prumada`, `Vigas` (`Trechos Alt+S`, guias `Nó`/`Vão`/`Cisalhamento`), `Lajes` (`Positiva`/`Negativa`), `Escadas`, `Sapatas` e `Blocos`, tabela completa de deslocamentos de vigas via `Deslocamentos (Alt+X)` + exportação `GDWG` DXF (`analyze deflections` / `eberick_analyze_deflections`), presets de processamento (`portico|elu|els|completo`) e enriquecimento automático com relatórios HTML (`Memória\` e `Documentos\Eberick\`).
- [x] **Otimização iterativa/interativa de armaduras e seções:** diagnóstico automático priorizado (`P1 ELU`, `P2 ELS-DEF`, `P3 Taxa/Esbeltez`, `P4 Descongestionamento de Bitolas` via `optimize plan`), **avaliação nativa de custos por seção (`Alt+J` / `Otimização Alt+B`)** configurando materiais, altura/largura, múltiplos e tentativas com leitura da tabela HTML e destaque da seção vencedora em negrito (`optimize evaluate` / `eberick_optimize_evaluate`), edição direta de seções com proteção `b <= h` (`optimize edit-section`), troca segura de bitolas permitidas (`optimize set-rebar`) e ciclo iterativo Antes vs Depois (`optimize run`), tudo em dry-run por padrão (CLI + 6 ferramentas MCP).
- [ ] **Avaliação e racionalização de elementos:** após a otimização de armaduras, identificar elementos que estejam resistindo a pouco esforço e que não sejam essenciais para a estabilidade global do pórtico (em especial pilares e fundações), sugerindo remoções/simplificações ao projetista.
- [ ] **Relatório executivo avançado com gráficos:** evolução do relatório Markdown para HTML interativo com gráficos intuitivos para o projetista.
- [ ] **Geração de pranchas executivas:** automação completa da geração de pranchas executivas em DXF com formatação completa, incluindo carimbo, legendas, escalas, cotas, numeração de pavimentos, detalhes de pilares, vigas e lajes.
- [ ] **Conferência de incompatibilidades**: Comparar as plantas do Eberick com as plantas do IFC e verificar se há diferenças, elementos estruturais visíveis, e relatar ao projetista.
- [ ] **Conferência de pranchas**: verificar se todos os elementos das pranchas de formas estão detalhados nos elementos de detalhamento, se as dimensões são condizentes, se os detalhes estão corretos e completos, se as cotas estão corretas e completas e se todos os textos estão visíveis (evitar sobreposições).


---

## Licença & Contribuições

Distribuído sob licença [MIT](LICENSE). Veja [CONTRIBUTING.md](CONTRIBUTING.md) para saber como contribuir com novos comandos, crawlers de outras versões do Eberick ou itens do Roadmap.

