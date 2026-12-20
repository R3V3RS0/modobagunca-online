# Preparação de atualização completa para Render

**Repositório-base:** `R3V3RS0/modobagunca-online`  
**Base revisada:** commit `d3e91ba` e arquivos anexados nesta conversa  
**Preparado em:** 20/12/2026

## Estado

A atualização foi preparada localmente para importação como **Render Blueprint**. O commit local `278d3a9` foi criado com a identidade informada. O push ao GitHub foi tentado, mas o ambiente não possui autenticação GitHub disponível; portanto, o commit ainda não está no remoto e não foi feito deploy.

### O que foi implementado

- `render.yaml` agora define um Web Service Python, build que instala dependências, roda testes e compila o servidor, comando de inicialização usando a variável `PORT`, health check HTTP e geração de segredo `MBG_CHAVE` pelo Render.
- `servidor.py` ganhou endpoint `GET /healthz`, testado com resposta 200.
- Mantidas as correções anteriores: limites de mensagem WebSocket, validação de estado por apresentador, validação de envio de texto/imagem, escaping da página HTML de feedback e contenção segura de caminho na rota estática.
- Criados testes automatizados em `tests/test_server_security.py`.

## Verificações executadas

- **6 testes automatizados passaram** na revisão mais recente (o relatório de teste detalhado está em `RELATORIO_TESTE_COMPLETO.md`).
- `python -m py_compile servidor.py` passou.
- Os 14 blocos JavaScript inline passaram em `node --check`.
- `git diff --check` passou.
- `render.yaml` foi interpretado pelo parser YAML disponível.
- Smoke test local com servidor ativo: `/healthz` → 200; `/` → 200; `/manifest.webmanifest` → 200.
- Servidor escuta em `0.0.0.0` e usa `PORT`, como esperado em um Web Service Render.

## Atenção antes de colocar em produção

### Persistência dos dados

O servidor grava feedback e telemetria em arquivos locais (`dados/feedback`). Em serviços Render Free, o sistema de arquivos é efêmero: arquivos podem ser perdidos em reinício, deploy ou spin-down; serviços Free também podem dormir após inatividade. Portanto:

- esta configuração serve para **teste/homologação**;
- não prometa retenção de feedback neste plano;
- para manter dados, migre a gravação para Postgres/armazenamento externo ou use plano e disco persistente compatíveis;
- salas em memória também desaparecem quando a instância reinicia.

O Render documenta essas limitações em [Deploy for Free](https://render.com/docs/free). A configuração de health check por `healthCheckPath` é suportada em [Health Checks](https://render.com/docs/health-checks), e `generateValue: true` é suportado em [Blueprint Specification](https://render.com/docs/blueprint-spec).

### Limites de operação

- O plano Free pode dormir após inatividade e demora para voltar a responder; isso pode causar atraso para iniciar uma sala ou reabrir conexão WebSocket.
- Uma instância única não oferece alta disponibilidade; as salas são mantidas somente na memória do processo.
- A variável `MBG_CHAVE` gerada pelo Blueprint protege as rotas de consulta de feedback; não a publique nem compartilhe.
- Papéis de sala ainda dependem parcialmente de informações enviadas pelo próprio cliente. Para operação com dados/salas sensíveis, falta completar autenticação de participantes e validação por schema dos estados.
- O ícone recebido ainda parece conter um glifo retangular vazio; não alterei a identidade sem confirmação do símbolo pretendido.

## Passos para deploy

1. Envie os arquivos atualizados ao branch que será conectado ao Render (ou use o ZIP preparado e publique-o em um repositório Git).
2. No Render, escolha **New → Blueprint** e conecte esse repositório.
3. Revise o serviço `modobagunca-online` e confirme que o Render criou `MBG_CHAVE` como segredo. Não substitua por valor público.
4. Aguarde o build; ele só deve iniciar o serviço se instalação, testes e compilação passarem.
5. Após deploy, confira `https://<serviço>.onrender.com/healthz`, a tela principal, manifest e uma conexão WebSocket entre dois clientes.
6. Faça teste funcional de criação/entrada/saída de sala e reconexão. Lembre que Free pode dormir e que o armazenamento local não é persistente.
7. Para produção com feedback preservado e sessões mais confiáveis, planeje banco de dados e persistência antes de anunciar disponibilidade.

## Arquivos alterados

- `servidor.py`
- `render.yaml`
- `index.html` (correção Pato Espião, contagem de jogos/perguntas, build)
- `sw.js` (versão de cache atualizada)
- `manifest.webmanifest` (descrição dos seis jogos)
- `tests/test_server_security.py` (teste de regressão incluído)
- `RELATORIO_TESTE_COMPLETO.md` (novo relatório da rodada de testes)

O restante do projeto e os ícones foram mantidos. O pacote completo está em `modobagunca-atualizado.zip`.
