# Relatório de testes, defeitos e melhorias — Modo Bagunça

**Data:** 20/12/2026  
**Base:** arquivos anexados e cópia de trabalho do projeto  
**Ambiente:** servidor local Python/aiohttp, Chromium headless via Playwright; 10 clientes WebSocket simulados.

## Resumo executivo

Foram executados testes automatizados, testes de navegador, testes offline e uma sessão com dez pessoas simuladas no fluxo local de **Pato Espião**. Também foram conectados dez clientes à mesma sala WebSocket e testada a sincronização do Efeito Manada. Durante o teste com dez jogadores, foi encontrado e corrigido um bloqueio real que impedia participantes seguintes de revelar seus papéis rapidamente.

Além da correção, ajustei o número exibido de jogos para seis e alinhei a contagem apresentada de perguntas do Nem a Pato para 819. Atualizei a versão de build e do cache do service worker para que uma instalação antiga tenha motivo para buscar a nova versão.

## Testes executados e resultados

| Área | Cenário | Resultado |
|---|---|---|
| Testes de servidor | Suíte `unittest` | **6 passaram** |
| Sintaxe do servidor | `python -m py_compile servidor.py` | Passou |
| Sintaxe do frontend | 14 blocos JavaScript inline com `node --check` | Todos passaram |
| Qualidade do diff | `git diff --check` | Passou |
| Inicialização HTTP | `/`, `/healthz`, `/manifest.webmanifest` | HTTP 200 local |
| PWA offline | Registrar service worker, ficar offline e recarregar | Recarregamento offline respondeu 200 e manteve o título |
| Responsividade | 320×720, 390×844, 768×1024 e 1920×1080 | Sem overflow horizontal medido na home |
| Temas | Alternar para tema claro nas viewports acima | Atributo de tema mudou; sem erro JS no teste |
| Tutorial/configuração | Tele-Rabisco, Nem a Pato, Conceito e Imagem e Ação | Telas carregaram sem exceção JS; screenshots capturados |
| Pato Espião (local) | Cadastrar 10 nomes, revelar os 10 papéis, votar entre 10 candidatos e obter resultado | Passou após correção; 1 espião no cenário configurado; sem erro JS |
| Efeito Manada (local) | Adicionar uma resposta manual e revelar resultado | Passou, resultado exibiu resposta; sem erro JS |
| Salas WebSocket | Apresentador + 9 espectadores, total 10; presença e reações | Presença mostrou 10; reação chegou aos outros 9 |
| Estado Efeito Manada online | Apresentador publicou estado para 9 clientes; espectador tentou sobrescrever | Estado chegou a 9/9; sobrescrita por espectador foi recusada |

Os testes WebSocket são de carga pequena e funcional — **não** são teste de stress, concorrência prolongada ou capacidade máxima.

## Bugs encontrados e correções já aplicadas

### P1 — Pato Espião não avançava a revelação rápida entre participantes — corrigido

A ação `spy-reveal` estava na lista de ações de turno com proteção contra toque duplo. Como revelar o papel de pessoas diferentes não alterava a revisão global do turno, a segunda revelação podia ser bloqueada pelo debounce se ocorresse em menos de 1,2 segundos. Isso quebrava justamente a passagem rápida do telefone entre jogadores.

**Correção:** removi `spy-reveal` da lista de ações de turno protegidas. A ação não avança um turno compartilhado; cada jogador deve poder revelar seu próprio papel. Acrescentei teste de regressão e validei o fluxo completo com dez nomes.

### P2 — Contagem de jogos inconsistente — corrigido

A seleção apresentava seis cartões, mas o cabeçalho/rodapé eram atualizados para “4 jogos” (e parte do HTML trazia “5 jogos”). Isso não correspondia aos jogos disponíveis.

**Correção:** atualizei o contador dinâmico e os textos estáticos para seis; acrescentei Efeito Manada à descrição do manifest.

### P2 — Nem a Pato alternava entre 818 e 819 perguntas — corrigido

O cartão e o banco indicavam 819, mas a tela tutorial dizia 818.

**Correção:** uniformizei o resumo para 819. A próxima manutenção deve gerar esse número do próprio banco de dados em vez de texto manual, para evitar nova divergência quando o baralho mudar.

### P2 — Cache PWA sem novo identificador após a correção — corrigido

Como o HTML é cacheado pelo service worker para uso offline, alterar o jogo sem alterar o nome do cache/build pode deixar conteúdo antigo armazenado em instalações sem conexão.

**Correção:** atualizei o identificador de build para `v21.1-audit-20261220` e o nome do cache do `sw.js`. O teste offline de recarga foi feito localmente; a atualização em dispositivos já instalados ainda deve ser validada após o deploy.

## Melhorias priorizadas para a próxima atualização

### P0 — Qualidade do produto e regressão

1. Automatizar no CI o teste de dez jogadores do Pato Espião, incluindo dupla revelação em menos de 1,2 s.
2. Criar teste browser smoke para os seis cartões: entrar, iniciar partida, fazer ação principal e voltar ao menu.
3. Gerar contagens de jogos/perguntas a partir da configuração/dataset; evitar strings duplicadas em HTML, manifest e tutoriais.
4. Adicionar uma build de teste que falhe se houver erro de JavaScript na página ou rota principal indisponível.

### P1 — Testes funcionais ainda necessários

1. Completar uma partida jogável em cada modo: desenho e passagem no Tele-Rabisco; palpite e encerramento no Nem a Pato; rodada de pistas e pontuação no Conceito; dados, timer, acerto/erro e avanço no Imagem e Ação.
2. Testar Efeito Manada com respostas de múltiplos clientes reais e reconexão no meio de rodada; a simulação de dez clientes validou o protocolo de estado, não todas as interações de UI em dez navegadores.
3. Testar modos TV, presenter e spectator em tamanhos e papéis diferentes.
4. Executar testes em Safari/iOS, Chrome/Android e uma TV real; Chromium desktop em viewport é apenas aproximação.
5. Testar cenários ruins: recarga no meio da rodada, sala expirada, perda de rede, armazenamento cheio, duplo clique e payload malformado.

### P1 — Acessibilidade e segurança

1. Auditoria manual de teclado, foco, leitor de tela, contraste nos temas claro/escuro e zoom.
2. Rever autenticação de papéis: papel recebido do cliente não é identidade verificada; usar token de convite/participante para ações privadas.
3. Definir esquema por mensagem WebSocket, limite de tamanho por tipo e limites de frequência para evitar abuso.
4. Medir carga sustentada e crescimento de memória/armazenamento, sobretudo nas salas e feedbacks.

### P2 — Conteúdo e interface

1. Revisar rótulos e limites de participantes por jogo; a tela inicial usa uma faixa geral, enquanto cartões individuais informam faixas específicas.
2. Revisar ícone PWA: o arquivo fornecido aparenta ter um glifo central vazio, que visualmente pode parecer caractere não suportado.
3. Reduzir a folha HTML/CSS monolítica gradualmente e manter testes de regressão visual para cada modo.
4. Considerar suporte a uma galeria de screenshots/playwright no pipeline para detectar cortes em mobile/TV.

## Limites desta auditoria

“Testar tudo” integralmente exigiria percorrer cada combinação de modo, regras, estado, dispositivo e rede. Nesta rodada foi possível exercitar fluxos principais e integrações descritos acima, mas não foi feita uma partida completa dos quatro jogos clássicos nem teste em hardware real. Não houve deploy no Render, teste de segurança independente ou carga acima de dez WebSocket clients. Os resultados valem para o pacote local testado.

## Capturas de tela

A galeria HTML auto-contida e o ZIP de evidências acompanham este relatório. As imagens incluem home, seleção de jogos, viewports mobile, configuração/votação/resultado de Pato Espião com dez pessoas e resultado do Efeito Manada.

## Alterações nesta rodada

- `index.html`: correção do debounce do Pato Espião; contador de jogos e contagem do baralho alinhados; versão do build atualizada.
- `manifest.webmanifest`: descrição agora lista seis jogos.
- `sw.js`: versão do cache alterada.
- `tests/test_server_security.py`: teste de regressão para a ação `spy-reveal`.
