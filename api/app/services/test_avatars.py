import unittest
from unittest.mock import patch

import httpx

from app.services import avatars

ME = "0192f0aa-1111-4222-8333-444455556666"
OTHER = "0192f0aa-9999-4222-8333-444455556666"


class Kind(unittest.TestCase):
    def test_the_bytes_decide_and_not_the_name(self):
        self.assertEqual(avatars.kind_of(b"\xff\xd8\xff\xe0rest"), ("jpg", "image/jpeg"))
        self.assertEqual(avatars.kind_of(b"\x89PNG\r\n\x1a\nrest"), ("png", "image/png"))
        self.assertEqual(avatars.kind_of(b"RIFF\x00\x00\x00\x00WEBPrest"), ("webp", "image/webp"))
        for bad in (b"", b"<svg onload=alert(1)>", b"GIF89a", b"%PDF-1.7", b"RIFF\x00\x00\x00\x00WAVE"):
            self.assertIsNone(avatars.kind_of(bad), bad)


class Storage(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for name, value in (("supabase_url", "https://x.supabase.co"), ("supabase_service_key", "service-key")):
            p = patch.object(type(avatars.settings), name, value)
            p.start()
            self.addCleanup(p.stop)
        self.seen: list[httpx.Request] = []

    def answer(self, status: int):
        def handler(request):
            self.seen.append(request)
            return httpx.Response(status)
        return httpx.MockTransport(handler)

    async def test_a_photo_goes_under_its_owner_and_the_public_address_comes_back(self):
        url = await avatars.save(ME, b"\xff\xd8\xff", ("jpg", "image/jpeg"), self.answer(200))
        self.assertTrue(url.startswith(f"https://x.supabase.co/storage/v1/object/public/avatars/{ME}/"))
        self.assertTrue(self.seen[0].url.path.startswith(f"/storage/v1/object/avatars/{ME}/"))
        self.assertNotIn("service-key", url)
        self.assertIsNotNone(avatars.own_path(ME, url))

    async def test_a_refused_upload_is_an_error_and_not_a_broken_address(self):
        with self.assertLogs("idrak.avatars", "WARNING"), self.assertRaises(avatars.StorageError):
            await avatars.save(ME, b"x", ("jpg", "image/jpeg"), self.answer(403))

    async def test_only_ones_own_stored_photo_is_deleted(self):
        base = "https://x.supabase.co/storage/v1/object/public/avatars"
        for url in (None, "", "https://lh3.googleusercontent.com/a/photo", f"{base}/{OTHER}/a.jpg", f"{base}/{ME}/../{OTHER}/a.jpg", f"{base}/{ME}/"):
            await avatars.remove(ME, url, self.answer(200))
        self.assertEqual(self.seen, [])
        await avatars.remove(ME, f"{base}/{ME}/a.jpg", self.answer(200))
        self.assertEqual([(r.method, r.url.path) for r in self.seen], [("DELETE", f"/storage/v1/object/avatars/{ME}/a.jpg")])


if __name__ == "__main__":
    unittest.main()
