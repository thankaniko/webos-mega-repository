# Log de continuidade operacional — Mega Repository

Registro em ordem cronológica; ler integralmente antes de qualquer alteração, conferir HEADs e CI remotos e retomar a primeira pendência relevante. Não tratar o log como substituto da evidência atual. Nunca registrar credenciais. Acrescentar entradas somente quando houver evidência nova, mudança material ou bloqueio novo.

## 2026-12-03 (America/Araguaina)

### Estado validado
- main: `0b75ffb36cd7fda1fb6d1534160bd8b02e211b28` na última comparação; 82 apps e 27 fontes.
- experimental: `8a3efb6f2de8a40a508b9c0e1c9fb64235281d3a`, conferida antes da criação deste log.
- Correção `c47eddf532993a3594a6fc48506346d95956e225`: scripts/audit.py rejeita metadados AR/TAR/JSON e campos control duplicados, usa limite acumulado de expansão.
- Regressões `8a3efb6f2de8a40a508b9c0e1c9fb64235281d3a`: oito casos adicionados a tests/test_catalog_integrity.py.
- CI do commit experimental: [47242145179](https://github.com/thankaniko/webos-mega-repository/actions/runs/47242145179), completed/success confirmado. Não atribuir contagem de testes executados sem log de execução.
- Nenhum novo IPK publicado nem homologado fisicamente nesta etapa; main e feed BX não alterados.

### Próxima ação
1. Conferir upstream oficial de todos os IDs, priorizando Foxtended (verificar se a versão alegada 11.1 corresponde a 0.11.1); registrar cobertura, versões e falhas por fonte.
2. Validar binários candidatos com auditor corrigido, origem, SHA-256, tamanho, ID, versão, arquitetura, ausência de root e invariantes do catálogo. Publicar somente updates oficiais já catalogados que cumpram todos os gates autorizados. Novos apps exigem revisão.
3. Manter trabalho de auditor em experimental; não considerar CI offline equivalente à execução de IPK em TV. Se não houver acesso binário, registrar erro e não publicar.

### Restrições
Preservar main fora das publicações autorizadas, fontes válidas, bx-ut80-local-feed, projeto BX, dispositivos e credenciais. Não repetir a correção de duplicatas sem evidência de regressão. O SHA de criação deste log não é um novo SHA de código homologado.
