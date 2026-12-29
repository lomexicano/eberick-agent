# Contribuindo com o `eberick-agent`

Contribuições de engenheiros estruturais e desenvolvedores são muito bem-vindas! Este projeto une engenharia estrutural (normas brasileiras, lançamento no AltoQi Eberick, `.crq`) e automação moderna (CLI, MCP, IfcOpenShell, PyWinAuto).

---

## Como configurar o ambiente de desenvolvimento

```powershell
git clone https://github.com/lomexicano/eberick-agent.git
cd eberick-agent
pip install -e .
```

Verifique que os dois executáveis estão ativos:
```powershell
eberick-cli --help
eberick-cli schema search viga
```

---

## Áreas prioritárias para contribuição

1. **Pós-processamento, Racionalização e Relatórios (Roadmap principal):**
   - Automação de `Análise → Processar` e captura estruturada da janela de **Avisos e Erros** (ELU / ELS).
   - Extração de esforços, deslocamentos e taxas de armadura por elemento.
   - Otimização iterativa de armaduras e **avaliação de elementos** (identificação de pilares/fundações subutilizados e dispensáveis para a estabilidade global do pórtico).
   - Geração de relatório resumido em Markdown/HTML para revisão rápida do projetista.
   - Evolução do motor de pré-dimensionamento (`src/eberick_agent/core/presizer.py`) para otimização multi-critério.
2. **Compatibilidade com outras versões do Eberick:**
   - Os scripts em `src/eberick_agent/crawlers/` permitem remapear diálogos, IDs de controles e abas de novas versões do Eberick gerando JSONs atualizados em `src/eberick_agent/schemas/`.
3. **Novos elementos no formato `.crq`:**
   - Mapeamento e validação de elementos adicionais (furos em vigas, cargas concentradas, blocos de 3+ estacas, núcleos rígidos, alvenaria estrutural) documentados em `skills/eberick-crq/references/ESPECIFICACAO_CRQ.md`.
4. **Novas ferramentas MCP:**
   - Expor novos fluxos já existentes no `driver.py` como `@mcp.tool()` em `src/eberick_agent/mcp_server.py`.

---

## Boas práticas antes de abrir um Pull Request

- **Nunca suba arquivos sensíveis ou protegidos por direitos autorais:** projetos reais de clientes (`.prj`, `.ifc`, `.dwg`, `.dxf`), PDFs de normas técnicas (ABNT NBR) ou capturas de tela pessoais (já bloqueados no `.gitignore`).
- **Mantenha *dry-run* como padrão** em qualquer novo comando que altere configurações, crie elementos ou grave arquivos no Eberick (exigindo `--apply` / `apply=True`).
- **Nunca envie `Ctrl+A`** ao Eberick com um projeto aberto (`Ctrl+A` = *Abrir projeto estrutural*).
- Sempre teste com um croqui ou projeto sintético (veja `examples/gerar_exemplo_sintetico.py`).

