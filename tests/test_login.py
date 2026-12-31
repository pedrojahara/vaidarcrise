"""O login do Claude: o token longo vem do .env dos relatórios de investimento e, sem ele, vale o login normal."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import classify_news  # noqa: E402


class TokenLongo(unittest.TestCase):
    def le(self, texto):
        with tempfile.TemporaryDirectory() as d:
            arq = Path(d) / ".env"
            if texto is not None:
                arq.write_text(texto)
            with mock.patch.dict(os.environ, {"VDC_CLAUDE_ENV": str(arq)}):
                return classify_news._token_longo()

    def test_le_com_e_sem_aspas(self):
        self.assertEqual(self.le("OUTRA=x\nCLAUDE_CODE_OAUTH_TOKEN=abc\n"), "abc")
        self.assertEqual(self.le('CLAUDE_CODE_OAUTH_TOKEN= "abc" \r\n'), "abc")

    def test_sem_token_vale_o_login_normal(self):
        for texto in (None, "OUTRA=x\n", "CLAUDE_CODE_OAUTH_TOKEN=\n"):
            self.assertIsNone(self.le(texto))


if __name__ == "__main__":
    unittest.main()
