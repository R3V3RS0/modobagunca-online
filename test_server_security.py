import asyncio
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

import servidor


class FeedbackSecurityTests(AioHTTPTestCase):
    async def get_application(self):
        app = web.Application()
        app.router.add_get("/__test_feedback_page", servidor.fb_pagina)
        return app

    async def test_feedback_page_escapes_untrusted_fields(self):
        rows = [{
            "quando": '<img src=x onerror="alert(1)">',
            "nota": 4,
            "tipo": '<script>alert(1)</script>',
            "msg": '<svg onload="alert(1)">',
            "nome": '<iframe srcdoc="x">',
            "jogo": '<b>game</b>',
            "versao": '" onmouseover="alert(1)',
        }]
        with patch.object(servidor, "fb_chave", return_value=""), patch.object(
            servidor, "fb_ler", return_value=rows
        ):
            response = await self.client.get("/__test_feedback_page")
            body = await response.text()
        self.assertEqual(response.status, 200)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn("&lt;img", body)
        self.assertIn("&lt;iframe", body)
        self.assertNotIn("<script>alert(1)</script>", body)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")


class StaticRouteSafetyTests(AioHTTPTestCase):
    async def get_application(self):
        return servidor.criar_app()

    async def test_health_check_is_ready_for_render(self):
        response = await self.client.get("/healthz")
        self.assertEqual(response.status, 200)
        self.assertTrue((await response.json())["ok"])

    async def test_valid_manifest_is_available(self):
        response = await self.client.get("/manifest.webmanifest")
        self.assertEqual(response.status, 200)
        self.assertIn("application/manifest+json", response.headers.get("Content-Type", ""))

    async def test_missing_or_traversal_path_is_not_served(self):
        response = await self.client.get("/../etc/passwd", allow_redirects=False)
        self.assertIn(response.status, (400, 404))

    async def test_non_presenter_cannot_publish_shared_game_state(self):
        presenter = await self.client.ws_connect("/ws")
        await presenter.receive_json()  # welcome
        await presenter.send_json({"type": "create", "name": "Host"})
        created = await presenter.receive_json()
        code = created["code"]
        # Presence is also sent after created.
        await presenter.receive_json()

        player = await self.client.ws_connect("/ws")
        await player.receive_json()  # welcome
        await player.send_json({"type": "join", "code": code, "role": "player", "name": "Player"})
        await player.receive_json()  # joined
        await player.receive_json()  # presence broadcast to player
        await presenter.receive_json()  # peer-ready notification
        await presenter.receive_json()  # updated presence

        await player.send_json({"type": "pato-state", "pato": {"winner": "attacker"}})
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(presenter.receive_json(), timeout=0.15)
        await player.close()
        await presenter.close()


if __name__ == "__main__":
    unittest.main()
