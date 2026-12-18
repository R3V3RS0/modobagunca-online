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
import io
import json
import os
import random
import secrets
import socket
import string
import sys
from pathlib import Path

from aiohttp import WSMsgType, web

RAIZ = Path(__file__).resolve().parent
PORTA = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", 8000))
# no Render/Fly/Railway a porta chega na variável PORT — assim funciona com ou sem argumento
SALAS: dict[str, "Sala"] = {}

ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sem I/O/0/1 (confunde na leitura)

# campos de estado que nunca saem do aparelho do apresentador
ESCONDIDOS = ("currentWord", "currentHint", "usedWords", "wordRevealed")
ESCONDIDOS_CONCEPT = ("word", "hint", "usedWords", "lastPoints")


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


def sem_palavra_secreta(estado):
    """Tira do estado tudo que não pode sair do aparelho do apresentador.

    O apresentador é o único que conhece a palavra da rodada; a TV, o espectador e o
    jogador recebem o tabuleiro (equipes, placar, categoria), nunca a resposta.
    """
    if not isinstance(estado, dict):
        return estado
    limpo = {k: v for k, v in estado.items() if k not in ESCONDIDOS}
    conceito = limpo.get("concept")
    if isinstance(conceito, dict):
        limpo["concept"] = {k: v for k, v in conceito.items() if k not in ESCONDIDOS_CONCEPT}
        limpo["concept"]["category"] = None
    return limpo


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
        self.tel: dict | None = None
        self.tel_dono: str | None = None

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

    async def estado_para(self, alvo: Cliente) -> None:
        if self.estado is None:
            return
        await alvo.enviar(
            {
                "type": "state",
                "state": self.estado,
                "config": self.config,
                "now": int(asyncio.get_running_loop().time() * 1000),
                "revision": self.revisao,
            }
        )

    # -- entrada -------------------------------------------------------
    async def entrar(self, cli: Cliente, papel: str, nome: str) -> None:
        cli.papel = papel or "viewer"
        cli.nome = nome or cli.papel
        self.clientes[cli.id] = cli
        if cli.papel == "presenter" and (self.apresentador is None or self.apresentador not in self.clientes):
            self.apresentador = cli.id

        url = f"{self.base_url}?room={self.codigo}&role=spectator"
        await cli.enviar(
            {
                "type": "created" if cli.papel == "presenter" else "joined",
                "code": self.codigo,
                "role": cli.papel,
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
        if self.tel:
            await cli.enviar({"type": "tel-state", "tel": self.tel, "forPlayer": None})
        if self.pato:
            await cli.enviar({"type": "pato-state", "pato": self.pato})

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
            SALAS.pop(self.codigo, None)


# --------------------------------------------------------------------- websocket
async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=8 * 1024 * 1024)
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
            tipo = dados.get("type")

            if tipo == "create":
                sala = Sala(novo_codigo(), base_da_requisicao(request))
                SALAS[sala.codigo] = sala
                await sala.entrar(cli, "presenter", dados.get("name", "Apresentador"))
                continue

            if tipo == "join":
                codigo = str(dados.get("code", "")).upper().strip()[:5]
                alvo = SALAS.get(codigo)
                if alvo is None:
                    await cli.enviar({"type": "error", "message": f"Sala {codigo} não encontrada. Confira o código."})
                    continue
                sala = alvo
                await sala.entrar(cli, dados.get("role", "viewer"), dados.get("name", ""))
                continue

            if sala is None:
                continue

            if tipo == "leave":
                await sala.sair(cli)
                await cli.enviar({"type": "left"})
                sala = None
                continue

            if tipo == "state":
                if cli.id != sala.apresentador:
                    continue
                sala.estado = sem_palavra_secreta(dados.get("state"))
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
                sala.tel = dados.get("tel")
                for outro in list(sala.clientes.values()):
                    if outro.id != cli.id:
                        await outro.enviar({"type": "tel-state", "tel": sala.tel, "forPlayer": None})
                continue

            if tipo == "tel-submit":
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
                sala.pato = dados.get("pato")
                for outro in list(sala.clientes.values()):
                    if outro.id != cli.id:
                        await outro.enviar({"type": "pato-state", "pato": sala.pato})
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
async def index(request: web.Request) -> web.StreamResponse:
    return web.FileResponse(RAIZ / "index.html", headers={"Cache-Control": "no-cache"})


async def ws_config(request: web.Request) -> web.Response:
    """Sinaliza ao app que esta origem tem servidor de salas (liga o botão online)."""
    return web.json_response({"online": True}, headers={"Cache-Control": "no-store"})


async def sw_sem_cache(request: web.Request) -> web.StreamResponse:
    """Serve o sw.js do disco se existir; senão devolve um service worker mínimo.

    Na versão de arquivo único (index.html gigante + servidor.py) não existe sw.js na
    pasta: sem isso o navegador registrava /sw.js e levava 404 no console.
    """
    alvo = RAIZ / "sw.js"
    if alvo.is_file():
        return web.FileResponse(alvo, headers={"Cache-Control": "no-cache"})
    return web.Response(
        text=(
            'self.addEventListener("install", () => self.skipWaiting());\n'
            'self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));\n'
            'self.addEventListener("fetch", () => {});\n'
        ),
        content_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


def criar_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/ws-config.json", ws_config)
    app.router.add_get("/sw.js", sw_sem_cache)

    async def estatico(request: web.Request) -> web.StreamResponse:
        nome = request.match_info["caminho"]
        alvo = (RAIZ / nome).resolve()
        if not str(alvo).startswith(str(RAIZ)) or not alvo.is_file():
            raise web.HTTPNotFound()
        if alvo.suffix in {".png", ".webp", ".jpg", ".gif", ".woff2"}:
            return web.FileResponse(alvo, headers={"Cache-Control": "public, max-age=86400"})
        return web.FileResponse(alvo, headers={"Cache-Control": "no-cache"})

    app.router.add_get("/{caminho:.+}", estatico)
    return app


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
    web.run_app(criar_app(), host="0.0.0.0", port=PORTA, print=None)
