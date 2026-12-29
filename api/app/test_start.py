"""What the server loads before its first request."""
import os
import subprocess
import sys
import unittest


class WhatTheServerLoadsAtStart(unittest.TestCase):
    def test_the_file_libraries_wait_for_a_file(self):
        code = "import sys, app.main; print([m for m in ('openpyxl', 'fpdf', 'PIL', 'numpy') if m in sys.modules])"
        env = {**os.environ, "DATABASE_URL": "postgresql://nobody@127.0.0.1:1/none", "SUPABASE_JWT_SECRET": "x" * 40}
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(done.stdout.strip(), "[]", done.stderr[-500:])
