# Regras de Operação — AltoQi Eberick Agent

Ao operar o AltoQi Eberick via `eberick-cli` ou ferramentas MCP `eberick_*`, siga sempre estas regras:

1. **Nunca envie `Ctrl+A` com um projeto aberto:** no Eberick, `Ctrl+A` é o atalho global de *Abrir projeto estrutural* e interrompe o trabalho ativo.
2. **Dry-run antes de aplicar:** comandos destrutivos ou que gravam configurações (`project new`, `floors add/edit/copy`, `ifc align`, `ifc cut-plane`, `ifc export`, `config set`) executam em modo *dry-run* por padrão. Só passe `--apply` / `apply=True` quando o objetivo estiver claro e validado.
3. **Respeite o EmergencyStop:** nunca tente contornar `Ctrl+Shift+Q`, `Ctrl+C` ou cursor no canto superior esquerdo `(0, 0)`. Se disparar, pare imediatamente e avise o usuário.
4. **Regras essenciais de geração `.crq`:**
   - **Nunca gere `Erro L24`:** em pilares retangulares, mantenha sempre `b <= h` (`620 <= 625`); para pilares horizontais, rotacione `90°` (`612 = 1.570796`).
   - **Lajes em balanço:** devem sempre ser engastadas na viga de contorno (`671 = 3`) ou na laje adjacente do pavimento interno (`671 = 2` em ambas as lajes), desde que a laje interna possa receber esse engaste estruturalmente (não é possível engastar em laje unidirecional com vigotas no sentido transversal ao balanço).
   - **Alturas de vigas:** múltiplos de `10 cm` são uma sugestão prática de caixaria, não regra obrigatória.
   - **Unidades no `.crq`:** coordenadas em `cm`, ângulos em `rad`, carga linear extra (`763`) em `kgf/cm` (`kgf/m ÷ 100`), carga de área em `kgf/cm²` (`kgf/m² ÷ 10000`), peso específico de parede (`702`) em `kgf/cm³` (`kgf/m³ ÷ 1000000`).
5. **Escala em `Desenho` (`import-dxf`):** ao importar DXFs em centímetros (como os gerados por `ifc plan`), use `--scale-mode auto --orig-scale 1:1 --orig-unit Centímetros` (a opção *"Não converter"* aplica a escala do desenho, ex.: 50× em 1:50).

