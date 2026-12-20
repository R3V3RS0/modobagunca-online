# Modo Bagunça v25 Lite

Versão otimizada do projeto completo. Preserve a estrutura de pastas ao publicar: o `index.html`, `servidor.py`, `sw.js`, `render.yaml`, `requirements.txt`, `manifest.webmanifest`, ícones, `tests/` e a pasta `assets/` precisam ficar juntos na raiz do repositório.

## O que mudou

- CSS, JavaScript e imagens foram separados do HTML em arquivos próprios.
- CSS e JavaScript são servidos com gzip.
- Arquivos de ativos recebem nomes com hash/versão e cache longo; quando o conteúdo muda, o nome muda junto.
- O service worker guarda offline o HTML, o CSS e os scripts principais e armazena imagens depois do primeiro acesso.
- Rotas de segurança, WebSocket e jogo online foram mantidas.

## Publicação

O arquivo `.zip` é um pacote de código-fonte, não é o site pronto para servir se for enviado sozinho ao GitHub/Render. Extraia-o e publique **o conteúdo mantendo as pastas**, de modo que `render.yaml` e `servidor.py` fiquem na raiz do repositório e `assets/` permaneça como pasta.

O `render.yaml` deste projeto configura o serviço web e o comando de build. Com o repositório conectado ao Render, um novo deploy executará os testes automaticamente.

## Rodar localmente

Instale as dependências e inicie o servidor Python:

```bash
pip install -r requirements.txt
python servidor.py
```

Abra `http://localhost:8000/`.

## Validar antes de publicar

```bash
python -m unittest discover -s tests -v
python -m py_compile servidor.py
```

Os arquivos JavaScript individuais ficam em `assets/js/` e o CSS compilado está em `assets/css/`.

## Observação sobre QR online

O modo local funciona sem servidor de salas; para criar salas QR e conectar aparelhos, publique/exponha o serviço `servidor.py` em uma origem acessível por todos os aparelhos.
