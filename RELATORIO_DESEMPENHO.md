# Relatório final — Modo Bagunça v25 Lite

**Data:** 20/12/2026  
**Escopo:** otimização de entrega do site, testes automatizados e smoke test em Chromium móvel local. Não é medição do Render nem teste físico em rede móvel.

## Resultado em uma frase

A página principal foi reduzida de **2.559.403 bytes para 76.644 bytes** — aproximadamente **97% menor**. CSS e JavaScript passaram a ser ativos externos com gzip e cache versionado; imagens foram separadas em arquivos reutilizáveis.

## Medidas comparativas

| Item | Antes | v25 Lite |
|---|---:|---:|
| `index.html` sem gzip | 2.559.403 bytes | 76.644 bytes |
| HTML comprimido com gzip (ensaio local) | 1.404.325 bytes | 16.802 bytes |
| Maior bloco JavaScript dentro do HTML | 1.255.909 bytes | 0 bytes; scripts externos |
| Scripts executáveis | 15 blocos inline | 14 arquivos externos versionados + script pequeno de tema inline |
| CSS | 13 blocos inline (aprox. 277 KB) | 1 CSS externo de 113.037 bytes, gzip de aproximadamente 25 KB |
| Imagens | Base64 dentro do HTML/JS/CSS | 44 arquivos externos, aproximadamente 1.142.274 bytes no total |

Em uma navegação nova em Chromium sem service worker anterior, a página solicitou **19 recursos**, com soma de `Content-Length` conhecida de **321.362 bytes**. Esse valor inclui HTML, CSS/JS comprimidos e imagens carregadas na tela inicial; não é uma medida universal de todas as telas ou redes.

A melhora de tamanho da página principal é direta. O ganho no tempo percebido depende de rede, cache, aparelho e imagens que o usuário abrir. Não afirmo um tempo de carregamento do Render, pois a versão não foi publicada neste teste.

## Otimizações feitas

1. CSS movido para `assets/css/` e combinado na ordem original.
2. 14 blocos JavaScript movidos para `assets/js/`, preservando a ordem de execução; carregamento com `defer`.
3. Imagens Base64 externalizadas e deduplicadas em `assets/images/` com nomes derivados do conteúdo.
4. CSS e JavaScript servidos com gzip quando o navegador oferece suporte.
5. Ativos CSS/JS com nomes versionados servidos com cache imutável de um ano; o HTML permanece revalidável.
6. Service worker atualizado para pré-armazenar HTML, CSS e JavaScript essenciais e armazenar imagens após o acesso.
7. Metadados de build identificam a entrega como v25 Lite; o título apresentado segue o nome do jogo.

## Testes executados

- `python -m unittest discover -s tests -v`: **11 testes passaram**.
- `python -m py_compile servidor.py`: passou.
- `node --check` em cada arquivo JavaScript externo e no `sw.js`: passou.
- `git diff --check`: passou.
- Chromium: página inicial e Nem a Pato carregaram sem erros JavaScript nem requisições falhas.
- Viewports de 360, 390, 768 e 1440 px: sem overflow horizontal na página inicial.
- Pacote extraído do ZIP: sala QR criada; jogador entrou, aumentou o palpite e enviou; o apresentador recebeu o valor.
- Chromium: service worker instalado, navegador ficou offline e página recarregou; o núcleo do jogo continuou disponível.

## Limites e notas

- O bloco grande de dados do mecanismo principal ainda é carregado em toda visita. Dividir o código por jogo pode reduzir mais o primeiro acesso, mas requer uma refatoração adicional porque os jogos compartilham estado e funções globais; não fiz isso para evitar quebrar os fluxos.
- Todas as imagens externas somam cerca de 1,14 MB quando acessadas. O carregamento efetivo varia conforme a tela e o lazy loading já existente.
- Cache imutável depende dos nomes versionados; não renomeie manualmente um arquivo em `assets/` sem atualizar sua referência no HTML/service worker.
- A rota QR/WebSocket exige que o servidor online esteja ativo e acessível pela internet ou rede local adequada.
- Ainda falta validar em produção após a publicação: HTTPS, domínio/QR em celular real, cache frio/quente, Lighthouse e funcionamento real do plano do Render.

## Status de publicação

Esta versão foi montada e testada no workspace. Não foi enviado ao GitHub nem implantado no Render.
