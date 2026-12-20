#!/usr/bin/env python3
"""
Modo Bagunça — servidor de salas para jogar ONLINE na rede local (ou num host com WebSocket).

Uso:
    pip install aiohttp qrcode pillow
    python3 servidor.py 8000
    # notebook: http://localhost:8000   celulares: http://SEU-IP:8000  (mesmo Wi-Fi)

Protocolo (JSON por WebSocket em /ws):
    cliente -> servidor : create | join | leave | state | request-state |
                          reaction | signal | tel-claim | tel-state | tel-submit | pato-state
    servidor -> cliente : welcome | created | joined | presence | state | reaction |
                          notice | error | signal | peer-ready | tel-* | pato-state | left

O site publicado em hospedagem estática serve o jogo inteiro OFFLINE; este arquivo é o
único pedaço que exige um processo rodando (WebSocket não existe em hospedagem estática).
"""
import asyncio
import base64
import gzip
import io
import json
import html
import os
import random
import re
import secrets
import socket
import string
import sys
import time
from pathlib import Path

from aiohttp import WSMsgType, web

RAIZ = Path(__file__).resolve().parent
PORTA = (int(sys.argv[1]) if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1].isdigit()
         else int(os.environ.get("PORT", 8000)))
# no Render/Fly/Railway a porta chega na variável PORT — assim funciona com ou sem argumento
SALAS: dict[str, "Sala"] = {}

DEDUPE = {"total": 0}   # v9: comandos repetidos descartados (idempotência)

ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sem I/O/0/1 (confunde na leitura)


# --------------------------------------------------------------------- helpers
def ips_locais() -> list[str]:
    """Todos os IPv4 desta máquina (Wi-Fi, ponto de acesso, cabo)."""
    achados: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        achados.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
        ip = info[4][0]
        if ip not in achados:
            achados.append(ip)
    return [ip for ip in achados if not ip.startswith("127.")] or ["localhost"]


def ip_local() -> str:
    return ips_locais()[0]


HOST_PUBLICO = os.environ.get("MBG_HOST") or f"{ip_local()}:{PORTA}"
BASE_URL = os.environ.get("MBG_BASE_URL") or f"http://{HOST_PUBLICO}/index.html"


def novo_codigo() -> str:
    while True:
        codigo = "".join(random.choice(ALFABETO) for _ in range(5))
        if codigo not in SALAS:
            return codigo


def qr_data_uri(texto: str) -> str:
    """QR em data URI. Cai para um PNG transparente se a lib qrcode não existir."""
    try:
        import qrcode

        img = qrcode.make(texto, box_size=6, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
    except Exception:
        # sem qrcode/Pillow (comum em Termux): devolve um PNG mínimo em vez de quebrar a sala
        try:
            from PIL import Image

            buf = io.BytesIO()
            Image.new("RGB", (8, 8), (26, 16, 60)).save(buf, format="PNG")
        except Exception:
            buf = io.BytesIO(
                base64.b64decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
                )
            )
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


# --------------------------------------------------------------------- modelo
class Cliente:
    def __init__(self, ws: web.WebSocketResponse, cid: str):
        self.ws = ws
        self.id = cid
        self.nome = ""
        self.papel = ""
        # --- v9: idempotência de comandos ---
        self.comandos: list[str] = []      # últimos commandId aceitos deste aparelho
        self.repetidos = 0

    async def enviar(self, payload: dict) -> None:
        if not self.ws.closed:
            try:
                await self.ws.send_json(payload)
            except (ConnectionResetError, RuntimeError):
                pass


def base_da_requisicao(request: web.Request) -> str:
    """URL pública do jogo: respeita proxy/HTTPS (Render, Fly, Cloudflare…)."""
    proto = request.headers.get("X-Forwarded-Proto", request.scheme)
    host = request.headers.get("X-Forwarded-Host") or request.host
    return f"{proto}://{host}/index.html"


class Sala:
    def __init__(self, codigo: str, base_url: str = ""):
        self.codigo = codigo
        self.base_url = base_url or BASE_URL
        self.clientes: dict[str, Cliente] = {}
        self.apresentador: str | None = None
        self.estado: dict | None = None
        self.config: dict | None = None
        self.revisao = 0
        self.pato: dict | None = None
        self.ia: dict | None = None          # v12: tabuleiro do Imagem & Ação para a TV
        self.manada: dict | None = None      # v21: Efeito Manada (pergunta/respostas/resultado)
        self.tel: dict | None = None
        self.tel_dono: str | None = None
        # --- v8: sala que não cai ---
        self.jogo = ""                     # jogo atual (decide o papel do QR)
        self.sala_orfa: float | None = None  # quando ficou sem ninguém (None = tem gente)
        self.graca = float(os.environ.get("MBG_GRACA", "600"))  # segundos que a sala vazia sobrevive
        self.assumiu: str | None = None    # id de quem assumiu o comando nesta sessão

    # -- presença ------------------------------------------------------
    async def anunciar_presenca(self) -> None:
        lista = [
            {"id": c.id, "role": c.papel, "name": c.nome}
            for c in self.clientes.values()
        ]
        for c in list(self.clientes.values()):
            await c.enviar(
                {"type": "presence", "clients": lista, "presenterId": self.apresentador}
            )

    async def estado_para(self, alvo: Cliente, assumiu: bool = False) -> None:
        """Manda o estado atual. `assumiu=True` é para quem acabou de pegar o comando:
        o app só aplica estado recebido por apresentador quando vem com essa marca."""
        if self.estado is None:
            return
        carga = {
            "type": "state",
            "state": self.estado,
            "config": self.config,
            "now": int(asyncio.get_running_loop().time() * 1000),
            "revision": self.revisao,
        }
        if assumiu:
            carga["assume"] = True
        await alvo.enviar(carga)

    def papel_do_convite(self) -> str:
        """Papel que o QR/link entrega: no Telestrations o convidado desenha, nos outros assiste."""
        return "player" if self.jogo in {"telestrations", "pato"} else "spectator"

    def registrar_jogo(self, config=None, estado=None) -> None:
        """Descobre o jogo atual (config.gameKind) para o convite sair com o papel certo."""
        try:
            novo = ""
            for fonte in (config, estado):
                if not isinstance(fonte, dict):
                    continue
                for chave in ("gameKind", "game"):
                    valor = fonte.get(chave)
                    if isinstance(valor, str) and valor:
                        novo = valor
                        break
                if novo:
                    break
            if novo and novo != self.jogo:
                self.jogo = novo
        except Exception:
            pass

    async def assumir(self, cli: Cliente) -> None:
        """Alguém pega o comando da sala depois que o apresentador caiu."""
        if self.apresentador and self.apresentador in self.clientes:
            outro = self.clientes.get(self.apresentador)
            if outro is not cli:
                await cli.enviar({"type": "error", "message": "A sala já tem apresentador."})
                return
        self.apresentador = cli.id
        cli.papel = "presenter"
        self.assumiu = cli.id
        await self.estado_para(cli, assumiu=True)
        await cli.enviar({"type": "assumed", "code": self.codigo, "clientId": cli.id})
        for c in list(self.clientes.values()):
            if c.id != cli.id:
                await c.enviar({"type": "notice",
                                "message": f"{cli.nome or 'Alguém'} assumiu como apresentador."})
        await self.anunciar_presenca()

    # -- entrada -------------------------------------------------------
    async def entrar(self, cli: Cliente, papel: str, nome: str) -> None:
        cli.papel = papel or "viewer"
        cli.nome = nome or cli.papel
        self.clientes[cli.id] = cli
        virou_apresentador = False
        if cli.papel == "presenter" and (self.apresentador is None or self.apresentador not in self.clientes):
            self.apresentador = cli.id
            virou_apresentador = True

        # o app lê ?room= e ?role= e entra sozinho ao abrir o link (quem escaneia o QR não digita nada)
        url = f"{self.base_url}?room={self.codigo}&role={self.papel_do_convite()}"
        await cli.enviar(
            {
                "type": "created" if cli.papel == "presenter" else "joined",
                "code": self.codigo,
                "role": cli.papel,
                "game": self.jogo,
                "joinUrl": url,
                "qrApi": qr_data_uri(url),
                "clientId": cli.id,
            }
        )
        await self.anunciar_presenca()
        if self.apresentador and self.apresentador != cli.id:
            await self.avisar_apresentador()
        if cli.papel != "presenter":
            await self.estado_para(cli)
        elif virou_apresentador and self.estado is not None:
            # quem assume precisa ver o jogo como estava (mesma revisão da TV)
            await self.estado_para(cli, assumiu=True)
        if self.tel:
            await cli.enviar({"type": "tel-state", "tel": self.tel, "forPlayer": None})
        if self.pato:
            await cli.enviar({"type": "pato-state", "pato": self.pato})
        if self.ia:
            await cli.enviar({"type": "ia", "ia": self.ia})

    async def avisar_apresentador(self) -> None:
        pres = self.clientes.get(self.apresentador or "")
        if pres:
            await pres.enviar(
                {"type": "peer-ready", "presenterId": self.apresentador}
            )

    async def sair(self, cli: Cliente) -> None:
        self.clientes.pop(cli.id, None)
        if self.apresentador == cli.id:
            self.apresentador = None
            for c in self.clientes.values():
                if c.papel == "presenter":
                    self.apresentador = c.id
                    break
        if self.tel_dono == cli.id:
            self.tel_dono = None
        await self.anunciar_presenca()
        if not self.clientes:
            # v8: a sala não morre na hora. Quem fechou o app por engano volta e acha tudo.
            self.sala_orfa = time.time()
            print(f"  ⏳ sala {self.codigo} vazia — guardada por {int(self.graca)}s")
        else:
            self.sala_orfa = None
            # (não manda "notice": o app escreve avisos na mesma linha do status e apagaria
            #  o "Conectado à sala …"; quem avisa é o botão flutuante da camada v8)


def limpa_salas_orfas() -> None:
    """Apaga salas que ficaram vazias além do tempo de graça."""
    agora = time.time()
    for codigo, sala in list(SALAS.items()):
        if not sala.clientes and sala.sala_orfa and agora - sala.sala_orfa > sala.graca:
            SALAS.pop(codigo, None)
            print(f"  🧹 sala {codigo} apagada (vazia há mais de {int(sala.graca)}s)")


# --------------------------------------------------------------------- websocket
async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=1024 * 1024)
    await ws.prepare(request)
    cli = Cliente(ws, secrets.token_hex(6))
    sala: Sala | None = None
    await cli.enviar({"type": "welcome", "clientId": cli.id})

    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                dados = json.loads(msg.data)
            except (ValueError, TypeError):
                continue
            if not isinstance(dados, dict):
                await cli.enviar({"type": "error", "message": "Mensagem inválida."})
                continue
            tipo = dados.get("type")
            # Limite adicional por mensagem, abaixo do teto do WebSocket.
            # Evita que estados enormes sejam replicados para todos os membros.
            if len(msg.data.encode("utf-8")) > 512 * 1024:
                await cli.enviar({"type": "error", "message": "Mensagem excede o limite permitido."})
                continue

            # --- v9: comando repetido (toque duplo/retry de rede) não vale duas vezes
            cmd = dados.get("commandId")
            if isinstance(cmd, str) and cmd:
                if cmd in cli.comandos:
                    cli.repetidos += 1
                    DEDUPE["total"] += 1
                    ev_conta("comando_repetido")
                    print(f"  ♻️  comando repetido ignorado ({cli.id[:6]} · {tipo})")
                    continue
                cli.comandos.append(cmd)
                if len(cli.comandos) > 80:
                    del cli.comandos[:40]

            if tipo == "create":
                limpa_salas_orfas()
                sala = Sala(novo_codigo(), base_da_requisicao(request))
                jogo = dados.get("gameKind")
                if isinstance(jogo, str) and jogo in {"telestrations", "pato", "mimicos", "concept"}:
                    sala.jogo = jogo
                SALAS[sala.codigo] = sala
                ev_conta("sala_criada")
                await sala.entrar(cli, "presenter", dados.get("name", "Apresentador"))
                continue

            if tipo == "join":
                limpa_salas_orfas()
                codigo = str(dados.get("code", "")).upper().strip()[:5]
                alvo = SALAS.get(codigo)
                if alvo is None:
                    await cli.enviar({"type": "error", "message": f"Sala {codigo} não encontrada. Confira o código."})
                    continue
                sala = alvo
                ev_conta("entrou", papel=str(dados.get("role", "viewer"))[:12])
                await sala.entrar(cli, dados.get("role", "viewer"), dados.get("name", ""))
                continue

            if sala is None:
                continue

            if tipo == "leave":
                await sala.sair(cli)
                await cli.enviar({"type": "left"})
                sala = None
                continue

            if tipo == "resume":
                # v9: aparelho que voltou pede o estado atual sem criar outro jogador
                await sala.estado_para(cli)
                await sala.anunciar_presenca()
                continue

            if tipo == "assume":
                ev_conta("assumiu")
                await sala.assumir(cli)
                continue

            if tipo == "state":
                if cli.id != sala.apresentador:
                    continue
                sala.registrar_jogo(dados.get("config"), dados.get("state"))   # v8: convite com o papel do jogo
                sala.estado = dados.get("state")
                sala.config = dados.get("config")
                sala.revisao = int(dados.get("revision") or 0)
                for outro in list(sala.clientes.values()):
                    if outro.id != cli.id:
                        await outro.enviar(
                            {
                                "type": "state",
                                "state": sala.estado,
                                "config": sala.config,
                                "now": dados.get("now"),
                                "revision": sala.revisao,
                            }
                        )
                continue

            if tipo == "request-state":
                await sala.estado_para(cli)
                continue

            if tipo == "tel-claim":
                nome = cli.nome or "Jogador"
                sala.tel_dono = str(dados.get("playerId"))
                for outro in list(sala.clientes.values()):
                    await outro.enviar(
                        {"type": "tel-claimed", "playerId": sala.tel_dono, "name": nome}
                    )
                continue

            if tipo == "tel-state":
                if cli.id != sala.apresentador:
                    continue
                sala.tel = dados.get("tel")
                for outro in list(sala.clientes.values()):
                    if outro.id != cli.id:
                        await outro.enviar({"type": "tel-state", "tel": sala.tel, "forPlayer": None})
                continue

            if tipo == "tel-submit":
                if cli.papel != "player":
                    continue
                image = dados.get("image")
                text = dados.get("text")
                if (image is not None and (not isinstance(image, str) or len(image) > 400_000)) or (text is not None and (not isinstance(text, str) or len(text) > 2_000)):
                    await cli.enviar({"type": "error", "message": "Envio inválido ou grande demais."})
                    continue
                for outro in list(sala.clientes.values()):
                    if outro.papel == "presenter":
                        await outro.enviar(
                            {
                                "type": "tel-submit",
                                "playerId": dados.get("playerId"),
                                "image": dados.get("image"),
                                "text": dados.get("text"),
                            }
                        )
                continue

            if tipo == "pato-state":
                if cli.id != sala.apresentador:
                    continue
                jogo_anterior = sala.jogo
                sala.registrar_jogo({"gameKind": "pato"}, dados.get("pato"))
                sala.pato = dados.get("pato")
                if jogo_anterior != sala.jogo:
                    url = f"{sala.base_url}?room={sala.codigo}&role={sala.papel_do_convite()}"
                    await cli.enviar({"type": "invite-updated", "game": sala.jogo,
                                      "joinUrl": url, "qrApi": qr_data_uri(url)})
                for outro in list(sala.clientes.values()):
                    if outro.id != cli.id:
                        await outro.enviar({"type": "pato-state", "pato": sala.pato})
                continue

            if tipo == "pato-action":
                action = dados.get("action")
                if cli.papel != "player" or sala.jogo != "pato" or not isinstance(action, dict):
                    await cli.enviar({"type": "error", "message": "Ação online de Nem a Pato inválida."})
                    continue
                kind = action.get("type")
                player = action.get("player")
                value = action.get("value")
                if (kind not in {"bid", "challenge", "guess"} or
                    not isinstance(player, int) or isinstance(player, bool) or player < 0 or player > 11 or
                    (kind in {"bid", "guess"} and (not isinstance(value, int) or isinstance(value, bool) or value < 0 or value > 999_999_999))):
                    await cli.enviar({"type": "error", "message": "Palpite inválido. Confira e tente novamente."})
                    continue
                apresentador = sala.clientes.get(sala.apresentador or "")
                if apresentador:
                    await apresentador.enviar({"type": "pato-action", "action": {"type": kind, "player": player, "value": value}})
                else:
                    await cli.enviar({"type": "error", "message": "O apresentador não está conectado."})
                continue

            if tipo == "ia":
                # Apenas o apresentador é autoridade do estado compartilhado.
                if cli.id != sala.apresentador:
                    continue
                sala.ia = dados.get("ia")
                for outro in list(sala.clientes.values()):
                    if outro.id != cli.id:
                        await outro.enviar({"type": "ia", "ia": sala.ia})
                continue

            if tipo == "manada":
                # v21: Efeito Manada — pergunta, respostas e resultado vão para todos da sala
                if cli.id != sala.apresentador:
                    continue
                sala.manada = dados.get("manada")
                for outro in list(sala.clientes.values()):
                    if outro.id != cli.id:
                        await outro.enviar({"type": "manada", "manada": sala.manada})
                continue

            if tipo == "reaction":
                for outro in list(sala.clientes.values()):
                    if outro.id != cli.id:
                        await outro.enviar(
                            {"type": "reaction", "emoji": dados.get("emoji", "👏"), "from": cli.id}
                        )
                continue

            if tipo == "signal":
                destino = dados.get("to")
                alvo = sala.clientes.get(str(destino))
                if alvo:
                    await alvo.enviar({"type": "signal", "from": cli.id, "data": dados.get("data")})
                continue

    finally:
        if sala is not None:
            await sala.sair(cli)
    return ws


# --------------------------------------------------------------------- http
async def healthz(request: web.Request) -> web.Response:
    """Health check ligero para el balanceador de Render."""
    return web.json_response({"ok": True, "service": "modobagunca-v25-lite"},
                             headers={"Cache-Control": "no-store"})


_GZIP_CACHE: dict[str, tuple[int, int, bytes]] = {}


def aceita_gzip(request: web.Request) -> bool:
    """Respeita Accept-Encoding, incluindo gzip;q=0."""
    for item in request.headers.get("Accept-Encoding", "").lower().split(","):
        partes = [parte.strip() for parte in item.split(";")]
        if partes[0] == "gzip":
            try:
                return float(partes[1].split("=", 1)[1]) > 0 if len(partes) > 1 else True
            except (ValueError, IndexError):
                return True
    return False


def gzip_arquivo(alvo: Path) -> bytes:
    """Comprime e mantém em memória a versão gzip dos ativos textuais."""
    stat = alvo.stat()
    chave = str(alvo)
    guardado = _GZIP_CACHE.get(chave)
    if guardado and guardado[:2] == (stat.st_mtime_ns, stat.st_size):
        return guardado[2]
    comprimido = gzip.compress(alvo.read_bytes(), compresslevel=6, mtime=0)
    _GZIP_CACHE[chave] = (stat.st_mtime_ns, stat.st_size, comprimido)
    return comprimido


async def index(request: web.Request) -> web.StreamResponse:
    alvo = RAIZ / "index.html"
    headers = {"Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    if aceita_gzip(request):
        return web.Response(body=gzip_arquivo(alvo), content_type="text/html", charset="utf-8",
                            headers={**headers, "Content-Encoding": "gzip"})
    return web.FileResponse(alvo, headers=headers)


async def ws_config(request: web.Request) -> web.Response:
    """Sinaliza ao app que esta origem tem servidor de salas (liga o botão online)."""
    return web.json_response({"online": True}, headers={"Cache-Control": "no-store"})


async def sw_sem_cache(request: web.Request) -> web.StreamResponse:
    """Serve o sw.js do disco se existir; senão gera o SW do arquivo único."""
    alvo = RAIZ / "sw.js"
    if alvo.is_file():
        return web.FileResponse(alvo, headers={"Cache-Control": "no-cache"})
    return web.Response(text=_sw_arquivo_unico(), content_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})


# --------------------------------------------------------------------- PWA na nuvem
# A versão de arquivo único não tem sw.js nem manifest.webmanifest no disco: o servidor
# gera os dois na hora. Sem isso o site da Render perde o modo offline e o "instalar app".
_MBG_NUVEM_EXTRA = True


def _marca_index() -> str:
    """Versão do cache: muda quando o index.html muda (deploy novo limpa o cache velho)."""
    try:
        st = (RAIZ / "index.html").stat()
        return f"{int(st.st_size)}-{int(st.st_mtime)}"
    except Exception:
        return "0"


def _sw_arquivo_unico() -> str:
    """Service worker de fallback, com a página e os CSS/JS versionados essenciais."""
    try:
        html_index = (RAIZ / "index.html").read_text(encoding="utf-8")
        ativos = re.findall(r'(?:src|href)="(/assets/(?:js|css)/[^\"]+)"', html_index)
    except OSError:
        ativos = []
    essenciais = json.dumps(["/", "/index.html", *ativos], ensure_ascii=False)
    return f"""const CACHE = "mbg-nuvem-{_marca_index()}";
const ESSENCIAIS = {essenciais};

self.addEventListener("install", (e) => {{
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ESSENCIAIS)).then(() => self.skipWaiting()));
}});

self.addEventListener("activate", (e) => {{
  e.waitUntil(
    caches.keys()
      .then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
}});

self.addEventListener("fetch", (e) => {{
  const u = new URL(e.request.url);
  if (u.origin !== location.origin) return;
  if (u.pathname.startsWith("/ws") || u.pathname.indexOf("/feedback") === 0 || u.pathname === "/evento") return;
  if (e.request.mode === "navigate") {{
    e.respondWith(
      fetch(e.request)
        .then((r) => {{
          if (r && r.ok) {{ const cp = r.clone(); caches.open(CACHE).then((c) => c.put("/index.html", cp)); }}
          return r;
        }})
        .catch(() => caches.match("/index.html"))
    );
    return;
  }}
  e.respondWith(caches.match(e.request).then((r) => r || fetch(e.request)));
}});
"""


MANIFESTO = {
    "name": "Modo Bagunça — jogos de festa",
    "short_name": "Modo Bagunça",
    "description": "Jogos de festa no celular, com sala online e modo offline.",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "orientation": "any",
    "background_color": "#0f172a",
    "theme_color": "#1a103c",
    "lang": "pt-BR",
    "categories": ["games", "entertainment"],
    "icons": [
        {"src": "/icone-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/icone-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/icone-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
}


def _icone(tamanho: int) -> bytes:
    """Desenha o ícone do app na hora (não precisa de arquivo no repositório)."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (tamanho, tamanho), "#2d1b69")
    d = ImageDraw.Draw(img)
    passos = 24
    for i in range(passos, 0, -1):
        f = i / passos
        cor = (int(45 + (147 - 45) * (1 - f)), int(27 + (51 - 27) * (1 - f)), int(105 + (234 - 105) * (1 - f)))
        d.rectangle([0, int(tamanho * (1 - f / 2)), tamanho, tamanho], fill=cor)
    r = tamanho // 4
    d.ellipse([tamanho * .5 - r, tamanho * .5 - r, tamanho * .5 + r, tamanho * .5 + r], fill="#fbbf24")
    olho = max(2, tamanho // 40)
    for dx in (-r // 3, r // 3):
        d.ellipse([tamanho * .5 + dx - olho, tamanho * .5 - olho * 1.6,
                   tamanho * .5 + dx + olho, tamanho * .5 + olho * .4], fill="#1a103c")
    d.arc([tamanho * .5 - r // 2, tamanho * .5 - r // 2, tamanho * .5 + r // 2, tamanho * .5 + r // 2],
          20, 160, fill="#1a103c", width=max(2, tamanho // 42))
    import io as _io
    saida = _io.BytesIO()
    img.save(saida, "PNG", optimize=True)
    return saida.getvalue()


async def manifest(request: web.Request) -> web.Response:
    alvo = RAIZ / "manifest.webmanifest"
    if alvo.is_file():
        return web.FileResponse(alvo, headers={"Cache-Control": "no-cache"})
    return web.json_response(MANIFESTO, headers={"Cache-Control": "no-cache"})


async def icone(request: web.Request) -> web.Response:
    try:
        tamanho = int(request.match_info.get("tam", "512"))
    except ValueError:
        tamanho = 512
    tamanho = 512 if tamanho >= 384 else 192
    alvo = RAIZ / f"icone-{tamanho}.png"
    if alvo.is_file():
        return web.FileResponse(alvo, headers={"Cache-Control": "public, max-age=86400"})
    return web.Response(body=_icone(tamanho), content_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


# --------------------------------------------------------------------- feedback
# O feedback do jogador é guardado numa pasta do próprio site: dados/feedback/*.jsonl
# (um JSON por linha, fácil de abrir no celular ou no computador).
FB_PASTA = RAIZ / "dados" / "feedback"
FB_LIMITE_ARQUIVO = 2 * 1024 * 1024        # 2 MB por mês de arquivo
FB_MINUTO: dict[str, list[float]] = {}     # freio simples contra enxurrada
FB_CHAVE_ARQUIVO = FB_PASTA / ".chave"
FB_VISTOS: dict = {}                       # impressão digital -> quando foi gravada (evita repetir)


def fb_chave() -> str:
    """Chave para ler o que chegou — aparece no log do servidor e em dados/feedback/.chave."""
    do_ambiente = os.environ.get("MBG_CHAVE") or os.environ.get("FB_CHAVE")
    if do_ambiente:
        return do_ambiente.strip()
    try:
        if FB_CHAVE_ARQUIVO.is_file():
            guardada = FB_CHAVE_ARQUIVO.read_text(encoding="utf-8").strip()
            if guardada:
                return guardada
        FB_PASTA.mkdir(parents=True, exist_ok=True)
        nova = secrets.token_urlsafe(9)
        FB_CHAVE_ARQUIVO.write_text(nova, encoding="utf-8")
        return nova
    except Exception:
        return ""


def fb_arquivo() -> Path:
    import datetime as _dt
    hoje = _dt.datetime.now()
    return FB_PASTA / f"feedback-{hoje:%Y-%m}.jsonl"


def fb_salvar(item: dict) -> dict:
    """Grava uma linha por feedback; o mesmo conteúdo não entra duas vezes."""
    import hashlib as _h, time as _t
    # clique duplo em "Enviar" gera dois registros iguais: dentro de 25 s, só entra um
    digital = _h.sha1((str(item.get("msg")) + "|" + str(item.get("nome")) + "|" +
                       str(item.get("nota")) + "|" + str(item.get("tipo"))).encode("utf-8")).hexdigest()
    agora_s = _t.time()
    if digital in FB_VISTOS and agora_s - FB_VISTOS[digital] < 25:
        return {"ok": True, "duplicado": True}
    FB_VISTOS[digital] = agora_s
    FB_PASTA.mkdir(parents=True, exist_ok=True)
    alvo = fb_arquivo()
    if alvo.is_file() and alvo.stat().st_size > FB_LIMITE_ARQUIVO:
        alvo = FB_PASTA / f"feedback-{alvo.stem[-7:]}-{secrets.token_hex(3)}.jsonl"
    with alvo.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return {"ok": True, "guardado": alvo.name}


def fb_ler(limite: int = 300) -> list:
    linhas: list = []
    if not FB_PASTA.is_dir():
        return linhas
    for arq in sorted(FB_PASTA.glob("feedback-*.jsonl")):
        try:
            for linha in arq.read_text(encoding="utf-8").splitlines():
                linha = linha.strip()
                if not linha:
                    continue
                try:
                    linhas.append(json.loads(linha))
                except Exception:
                    continue
        except Exception:
            continue
    return linhas[-limite:]


# --------------------------------------------------------------------- telemetria leve (v9.2)
# Eventos de sessão na MESMA pasta de feedback, em outro arquivo: sessoes-AAAA-MM.jsonl
# Regra: nada de texto livre, nome, código de sala ou palavra secreta. Só tipo + números.
EV_PASTA = FB_PASTA
EV_MINUTO: dict[str, list[float]] = {}
EV_CAMPOS = {"tipo", "ms", "versao", "jogo", "papel", "n"}
EV_MINUTO_LIMITE = 90                     # por endereço, por minuto


def ev_arquivo() -> Path:
    import datetime as _dt
    hoje = _dt.datetime.now()
    return EV_PASTA / f"sessoes-{hoje:%Y-%m}.jsonl"


def ev_salvar(item: dict) -> bool:
    import time as _t
    try:
        EV_PASTA.mkdir(parents=True, exist_ok=True)
        linha = dict(item)
        linha["ts"] = _dt_iso()
        with ev_arquivo().open("a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def _dt_iso() -> str:
    import datetime as _dt
    return _dt.datetime.now().isoformat(timespec="seconds")


def ev_conta(tipo: str, **extra) -> None:
    """Evento interno do servidor (criação de sala, entrada, saída, assume, dedupe)."""
    if os.environ.get("MBG_TELEMETRIA", "1").strip() in ("0", "off", "nao", "não"):
        return
    item = {"tipo": tipo}
    item.update({k: v for k, v in extra.items() if k in EV_CAMPOS})
    ev_salvar(item)


async def ev_post(request: web.Request) -> web.Response:
    """Recebe um evento do app: só campos da lista branca, com freio por endereço."""
    if os.environ.get("MBG_TELEMETRIA", "1").strip() in ("0", "off", "nao", "não"):
        return web.json_response({"ok": True, "desligado": True})
    try:
        dados = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text="json inválido")
    if not isinstance(dados, dict):
        raise web.HTTPBadRequest(text="json inválido")
    ip = request.remote or "?"
    agora = asyncio.get_event_loop().time()
    marcas = [t for t in EV_MINUTO.get(ip, []) if agora - t < 60]
    if len(marcas) >= EV_MINUTO_LIMITE:
        return web.json_response({"ok": False, "motivo": "muitos eventos"})
    marcas.append(agora)
    EV_MINUTO[ip] = marcas

    item = {}
    for k, v in dados.items():
        if k not in EV_CAMPOS:
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            item[k] = round(float(v), 1)
        elif isinstance(v, str):
            item[k] = v[:40]
    if not item.get("tipo"):
        raise web.HTTPBadRequest(text="falta tipo")
    item["origem"] = "app"
    return web.json_response({"ok": ev_salvar(item)})


async def fb_post(request: web.Request) -> web.Response:
    """Recebe um feedback do app e grava na pasta do site."""
    try:
        dados = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text="json inválido")
    if not isinstance(dados, dict):
        raise web.HTTPBadRequest(text="json inválido")

    # freio: 20 por minuto por endereço
    agora = asyncio.get_event_loop().time()
    ip = request.remote or "?"
    marcas = [t for t in FB_MINUTO.get(ip, []) if agora - t < 60]
    if len(marcas) >= 20:
        return web.json_response({"ok": False, "motivo": "muitos envios em 1 minuto"}, status=429)
    marcas.append(agora)
    FB_MINUTO[ip] = marcas

    texto = str(dados.get("msg") or "")[:1000]
    item = {
        "quando": str(dados.get("quando") or "")[:40] or __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "nota": int(dados.get("nota") or 0) if str(dados.get("nota") or "0").isdigit() else 0,
        "tipo": str(dados.get("tipo") or "")[:20],
        "msg": texto,
        "nome": str(dados.get("nome") or "")[:60],
        "jogo": str(dados.get("jogo") or "")[:40],
        "tela": str(dados.get("tela") or "")[:80],
        "versao": str(dados.get("versao") or "")[:40],
        "sala": str(dados.get("sala") or "")[:12],
        "diag": str(dados.get("diag") or "")[:1500],
    }
    if not item["msg"] and not item["nota"]:
        return web.json_response({"ok": False, "motivo": "vazio"}, status=400)
    resultado = fb_salvar(item)
    onde = resultado.get("guardado") or "(já estava: clique duplo)"
    print(f"  📥 feedback ({item['tipo'] or 'sem tipo'}, nota {item['nota']}) → {onde}")
    return web.json_response(resultado)


async def fb_get(request: web.Request) -> web.Response:
    """Lista o que chegou. Exige a chave (no log do servidor ou em dados/feedback/.chave)."""
    esperada = fb_chave()
    recebida = request.query.get("chave", "").strip()
    if esperada and recebida != esperada:
        return web.json_response({"ok": False, "motivo": "chave errada"}, status=403)
    itens = fb_ler()
    return web.json_response({"ok": True, "total": len(itens), "itens": itens},
                             headers={"Cache-Control": "no-store"})


async def fb_pagina(request: web.Request) -> web.Response:
    """Página simples para ler os feedbacks no navegador (celular)."""
    esperada = fb_chave()
    if esperada and request.query.get("chave", "").strip() != esperada:
        return web.Response(text="Falta a chave: abra /feedback?chave=SUA_CHAVE\n"
                                 "A chave está no log do servidor e em dados/feedback/.chave",
                            content_type="text/plain", status=403)
    itens = fb_ler()
    linhas = []
    for it in reversed(itens):
        estrelas = "★" * int(it.get("nota") or 0)
        linhas.append(
            "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                html.escape(str(it.get("quando", "")), quote=True),
                html.escape(estrelas or "—", quote=True),
                html.escape(str(it.get("tipo", "")), quote=True),
                html.escape(str(it.get("msg") or ""), quote=True),
                html.escape(str(it.get("nome") or "—"), quote=True),
                html.escape(str(it.get("jogo", "") + " · " + it.get("versao", "")), quote=True)))
    corpo = f"""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Feedbacks — Modo Bagunça</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;background:#0f0a24;color:#e9e5ff;margin:0;padding:18px}}
h1{{font-size:20px}}table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{text-align:left;padding:8px;border-bottom:1px solid #3a2c6b;vertical-align:top}}
th{{color:#b4a9e0;font-size:11px;text-transform:uppercase}}</style>
<h1>📥 Feedbacks recebidos — {len(itens)}</h1>
<p style="color:#b4a9e0">Pasta: dados/feedback/ · gere o .csv abrindo <code>/feedback.csv?chave=…</code></p>
<table><tr><th>quando</th><th>nota</th><th>tipo</th><th>mensagem</th><th>nome</th><th>jogo · versão</th></tr>
{''.join(linhas) or '<tr><td colspan=6>Nada ainda.</td></tr>'}</table>"""
    return web.Response(text=corpo, content_type="text/html", headers={
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
    })


async def fb_csv(request: web.Request) -> web.Response:
    import csv as _csv, io as _io
    esperada = fb_chave()
    if esperada and request.query.get("chave", "").strip() != esperada:
        raise web.HTTPForbidden(text="chave errada")
    saida = _io.StringIO()
    campos = ["quando", "nota", "tipo", "msg", "nome", "jogo", "tela", "versao", "sala"]
    escritor = _csv.DictWriter(saida, fieldnames=campos, extrasaction="ignore")
    escritor.writeheader()
    for it in fb_ler(limite=5000):
        escritor.writerow(it)
    return web.Response(text=saida.getvalue(), content_type="text/csv", charset="utf-8",
                        headers={"Content-Disposition": 'attachment; filename="feedbacks.csv"'})


def criar_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/index.html", index)
    app.router.add_get("/healthz", healthz)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/ws-config.json", ws_config)
    app.router.add_get("/sw.js", sw_sem_cache)
    app.router.add_get("/manifest.webmanifest", manifest)   # v9.2: PWA na nuvem
    app.router.add_get(r"/icone-{tam:\d+}.png", icone)
    app.router.add_post("/feedback", fb_post)
    app.router.add_post("/evento", ev_post)      # v9.2: telemetria leve
    app.router.add_get("/feedback", fb_get)
    app.router.add_get("/feedback.csv", fb_csv)

    async def estatico(request: web.Request) -> web.StreamResponse:
        nome = request.match_info["caminho"]
        raiz = RAIZ.resolve()
        alvo = (raiz / nome).resolve()
        try:
            alvo.relative_to(raiz)
        except ValueError:
            raise web.HTTPNotFound()
        if not alvo.is_file():
            raise web.HTTPNotFound()
        if alvo.suffix in {".js", ".css"}:
            # Assets gerados pelo build têm hash no nome; o URL muda quando o conteúdo muda.
            cache = "public, max-age=31536000, immutable"
            headers = {"Cache-Control": cache, "Vary": "Accept-Encoding"}
            if aceita_gzip(request):
                return web.Response(body=gzip_arquivo(alvo), content_type="text/javascript" if alvo.suffix == ".js" else "text/css",
                                    headers={**headers, "Content-Encoding": "gzip"})
            return web.FileResponse(alvo, headers=headers)
        if alvo.suffix in {".png", ".webp", ".jpg", ".jpeg", ".gif", ".svg", ".woff2"}:
            return web.FileResponse(alvo, headers={"Cache-Control": "public, max-age=31536000, immutable"})
        return web.FileResponse(alvo, headers={"Cache-Control": "no-cache"})

    app.router.add_get("/{caminho:.+}", estatico)
    return app


def anuncia_chave_feedback() -> None:
    """Mostra a chave que abre /feedback (também fica em dados/feedback/.chave)."""
    try:
        k = fb_chave()
        if k:
            print("  feedback: chave configurada; mantida fora dos logs")
            print("  pasta   : dados/feedback/ (ou MBG_CHAVE no ambiente)")
            print("=" * 58)
    except Exception:
        pass


def anuncia() -> None:
    """Mostra os endereços e um QR para os outros celulares escanearem."""
    print("=" * 58)
    print("  MODO BAGUNÇA — servidor de salas")
    print("=" * 58)
    print(f"  neste aparelho : http://localhost:{PORTA}/index.html")
    for ip in ips_locais():
        print(f"  outros celulares: http://{ip}:{PORTA}/index.html")
    print()
    print("  mesma rede Wi-Fi (ou conecte os outros no seu roteamento/AP).")
    print("  Deixe esta janela aberta durante a partida.")
    print()
    try:
        import qrcode

        q = qrcode.QRCode(border=1)
        q.add_data(BASE_URL)
        q.make(fit=True)
        q.print_ascii(invert=True)
        print(f"  QR acima = {BASE_URL}")
    except Exception:
        pass
    print("=" * 58)


if __name__ == "__main__":
    anuncia()
    anuncia_chave_feedback()
    web.run_app(criar_app(), host="0.0.0.0", port=PORTA, print=None)
