"""O raciocínio do Claude é o da chamada, e não o da configuração da máquina: os prazos das etapas foram medidos com ele."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import classify_news  # noqa: E402


class Raciocinio(unittest.TestCase):
    def test_toda_chamada_leva_o_nivel_no_settings(self):
        fim = subprocess.CompletedProcess([], 0, stdout=json.dumps({"structured_output": {}}), stderr="")
        for ferramentas in (None, ["WebSearch"]):
            with mock.patch.object(classify_news, "_suporta", return_value=False), \
                    mock.patch.object(classify_news.subprocess, "run", return_value=fim) as run:
                classify_news.chamar_claude("s", "p", {"type": "object"}, 1.0, ferramentas=ferramentas)
            cmd = run.call_args.args[0]
            self.assertEqual(json.loads(cmd[cmd.index("--settings") + 1]), {"env": {"CLAUDE_CODE_EFFORT_LEVEL": "medium"}})


if __name__ == "__main__":
    unittest.main()
