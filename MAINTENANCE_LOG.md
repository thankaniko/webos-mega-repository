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

## Continuidade — publicação de 14 atualizações (03/12/2026, horário de Tocantins)

- Log anterior lido antes das alterações. Auditoria experimental isolada habilitada no commit `55482fca0340def4ab703890d682b1d393ef4fc6`, sem modificar workflow da main.
- Auditoria [47244945666](https://github.com/thankaniko/webos-mega-repository/actions/runs/47244945666) concluída com sucesso; 82 entradas, 27 fontes, 14 propostas verificadas, 1 candidata não verificada. Artefato 15792982651, SHA-256 `9aa5ed993cc74e51264a072a19f71fdff04982a3a469309af8e62fad54ce2f91`, conferido contra bytes recuperados. Validação estática, não física.
- Candidatos existentes publicados: BiliTV 2.7.0; Chromium 1.1.23; Free My TV 2.0.0; IPTV 直播 1.1.62; Kick TV 1.6.3; Native Jelly 0.12.0; Nuvio TV 1.5.4; OcenFin 2026.11.29; Pylon 0.2.0; Stremio Origin 1.2.1; Tonalo 1.11.7; webOS IPTV Player 1.19.0; YouTube Foxtended 0.11.1; ytnative 0.2.81.
- Staging `daf1d0c0c4b04d301d8f566ce8b8f538bf507c0d`; CI de integridade [47245345826](https://github.com/thankaniko/webos-mega-repository/actions/runs/47245345826) success. Main publicada no commit `73ccab776eb638ddfbc94e4ea90a53b5b8edcdff`, apps.json blob `6b8066aa3825b2a4768a10179fc997fb7728a8c3`. Leitura do endereço raw pela integração GitHub confirmou conteúdo idêntico e Foxtended 0.11.1. Não houve inclusão/exclusão de IDs; fontes 27, requisitos anteriores preservados. Feed BX não alterado.
- Foxtended 0.11.1: ID youtube.leanback.v4, 216868 bytes, arch all, rootRequired false, SHA-256 `2f4f3554be9e037a502d64866d6be73271cf45ab88d030ef04bd7503d19689ba`, manifesto upstream conferido.
- Bloqueios: download local curl (6) Could not resolve host: github.com, contornado via Actions; ferramenta web não acessou raw, integração GitHub conseguiu. TV física não testada. Auditoria de feeds não comprova comparação individual de todos os 82 releases oficiais. Kodi rejeitado por host outside allowlist; TVHeadend rejeitado por update source changed; Xbox e demais candidatos restritos não publicados.
- Próxima ação: verificar auditoria após staging [47245345835](https://github.com/thankaniko/webos-mega-repository/actions/runs/47245345835) e CI da main; implementar cobertura individual de upstreams/IDs e investigar rejeições sem afrouxar gates. Não repetir publicação das 14 versões já integradas. Main e experimental têm commits distintos, portanto reconciliar diferenças antes de qualquer nova alteração de catálogo.
