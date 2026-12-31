---
name: eberick-automation
description: Opera o AltoQi Eberick via CLI (`eberick-cli`) ou servidor MCP (`eberick_*`), incluindo análise de arquivos IFC (níveis, paredes, lajes, aberturas, plantas DXF/PNG), criação de edificação, pavimentos e subníveis, alinhamento e plano de corte de IFC, janela Desenho, lançamento de escadas e leitura/edição de configurações.
---

# Automação do AltoQi Eberick (CLI & MCP)

Esta skill orienta o agente no uso completo das ferramentas `eberick_*` (MCP) e `eberick-cli` (CLI) para montar e operar projetos estruturais no AltoQi Eberick.

## Fluxo de Trabalho Ideal (IFC → CRQ → Eberick)

Quando o usuário fornecer um arquivo `.ifc` arquitetônico para estruturar do zero:

1. **Extrair dados do IFC e inicializar a edificação:**
   - Leia níveis, pés-direitos e contagem de elementos com `eberick_ifc_storeys` (ou `eberick-cli ifc storeys <arquivo.ifc>`).
   - Extraia as geometrias de paredes (eixos, espessuras, aberturas, camadas/cargas), lajes e escadas com `eberick_ifc_elements` (`min_wall_thickness_cm=7.0` filtra gradis e vidros de box).
   - Crie a nova edificação já com os pavimentos e alturas corretas via `eberick_project_new(..., floors=[...], apply=True)`.
   - Vincule o modelo 3D (`eberick_ifc_link`) e gere as plantas de referência nos pavimentos via **`eberick_ifc_cut_plane`** (nativo do Eberick, personalizando os grupos de elementos em `Elementos 3D`) **e/ou** importe plantas limpas em DXF na janela `Desenho` (`eberick_ifc_extract_plan` + `eberick_desenho_import_dxf` com `scale_mode="auto"`, `orig_scale="1:1"`, `orig_unit="Centímetros"`).
   - *Se a estrutura já existia antes do IFC:* use `eberick_ifc_align` (por deslocamento direto ou por 1/2 pontos de referência `from_ifc`/`to_struct`) para alinhar o IFC exatamente sobre a estrutura.

2. **Definir subníveis (níveis intermediários):**
   - Caso haja escadas com patamar intermediário ou desníveis, insira os níveis intermediários com `eberick_floors_add_intermediate(floor=..., height_cm=..., copy_pillars=False, apply=True)`.
   - Lembre-se: a altura do intermediário é medida em relação ao pavimento **inferior**, mas lançada no pavimento **superior**.

3. **Pré-dimensionar e gerar os croquis em `.crq` para todos os níveis e subníveis:**
   - Use **`eberick_presize_from_ifc`** / **`eberick_presize_from_dxf`** (ou `eberick-cli presize --ifc ... --mode frame|ratio --target-span 400 --beam-ratio 10|12 --out-crq-dir ...`) para lançar pilares respeitando o vão usual escolhido (`300–600 cm`, fora de aberturas), calcular esforços ELU/ELS (`mode='frame'`) ou relações rápidas (`mode='ratio'`, `1/10`, `1/12`), e gerar/refinar os `.crq` com base na skill **`eberick-crq`**.
   - Deixe o vão inclinado da escada aberto no `.crq` (o `.crq` não serializa lances inclinados entre pavimentos).

4. **Importar os `.crq` nos pavimentos e complementar elementos inclinados:**
   - Importe cada `.crq` no seu pavimento/subnível via `eberick_floors_import_crq(floor=..., crq_path=...)`.
   - Use `eberick_crq_beams` para obter os eixos geométricos reais das vigas (já somando excentricidades `644..647`) antes de lançar escadas por coordenadas via `eberick_stair_launch` (com `guide_lat1` / `guide_lat2` para bordos sem viga lateral).

## Referência Rápida de Comandos CLI

- **Offline (sem Eberick aberto):**
  - `eberick-cli ifc inspect <arquivo.ifc>` / `ifc storeys <arquivo.ifc>`
  - `eberick-cli ifc elements <arquivo.ifc> --storey "<pav>" --type all|walls|slabs|beams|columns|stairs|openings|spaces`
  - `eberick-cli ifc plan <arquivo.ifc> --storey "<pav>" --out-dxf <planta.dxf> --out-png <planta.png>`
  - `eberick-cli crq beams <arquivo.crq>` / `crq check-supports <arquivo.crq>` (audita apoios de eixos de vigas nos "nós grandes" de pilares/fundações)
  - `eberick-cli schema search <termo>` / `schema show <comando_ou_config>`
- **Online (Eberick aberto):**
  - `eberick-cli status` / `tree` / `tabs` / `croqui open "<pav>"`
  - `eberick-cli project new "<nome>" --dir "<pasta>" --floor "Nome:Altura:Rep" --apply`
  - `eberick-cli floors list|add|edit|intermediate|copy|import-crq|export-crq`
  - `eberick-cli ifc link|list|align|cut-plane|options|export`
  - `eberick-cli desenho open|import-dxf|origin|from-ifc`
  - `eberick-cli stair launch|landing` (`Fundo plano`, `Plissada`, `Rampa` + patamares)
  - `eberick-cli ramp launch` (rampas estruturais independentes `R1, R2...` nos 13 tipos de laje; dry-run sem `--apply`)
  - `eberick-cli inclined beam|bar|pillar-verticality|align-pillar` (vigas inclinadas `concreto`/`generica`/`metalica`, barras inclinadas `barraincl`, verticalidade de pilares `Automático`/`Vertical`/`Inclinado` e alinhamento `alincl`; dry-run sem `--apply`)
  - `eberick-cli cad prompt|send|run|locate|measure|check|check-supports|undo`
  - `eberick-cli cad layers profile|isolate|hide|list|set` (perfis de níveis `Geral`/`Personalizado`/etc., isolamento `isonivel`, desligamento `deslnivel` e edição de níveis na guia `Desenho`)
  - `eberick-cli cad copy-data|fixity|beam-links|foundation-links|slab-fixity|delete|beam-to-bar|pillar-to-node|convert-pillar|remove-stack|add-beam-span|divide-beam|unify-beams|rotate-pillar|node|fix-section|opening|camber|load|cut|renumber|move-text`
  - `eberick-cli cad draw|text|dim|line-tool|transform`
  - `eberick-cli elements find [--floor ...] [--sublevel ...] [--name ...] [--regex ...] [--type ...] [--crq ...]`
  - `eberick-cli elements get [nome] [--floor ...] [--sublevel ...] [--fields geometria,barras,bitolas,taxa_armadura,esforco_max,flecha_diferida_max,flecha_total_max,erro]`
  - `eberick-cli analyze process --preset portico|elu|els|completo|errors|report|deflections|elements`
  - `eberick-cli optimize plan|evaluate|edit-section|set-rebar|native|run` (dry-run por padrão; `--apply` para executar)
  - `eberick-cli config list|read|write|audit|get|set` (JSON semântico hierárquico, `Bitolas...`, auditoria NBR 6118/6123) / `cmd <comando_cad>` / `dialog inspect|fill|cancel`

## Requisitos e Segurança

- **Windows UIPI:** o Eberick e o terminal/cliente MCP devem rodar no mesmo nível de privilégio (usuário normal ou ambos como Administrador).
- **EmergencyStop:** `Ctrl+Shift+Q`, `Ctrl+C` ou mover o mouse para `(0, 0)` interrompe imediatamente qualquer automação.
- **Idioma/Versão testada:** AltoQi Eberick 2026 Infinity (PT-BR). Para mapear novas janelas ou versões, utilize os scripts em `src/eberick_agent/crawlers/`.

