import sys
import unittest
from pathlib import Path

from lorelib import command, guides, hook

STORE = r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.exe"


class PythonTest(unittest.TestCase):
    def test_names_the_running_interpreter(self):
        self.assertEqual(command.python("C:/py/python.exe", which=lambda n: STORE),
                         "C:/py/python.exe")

    def test_unknown_interpreter_falls_back_to_python(self):
        self.assertEqual(command.python(""), "python")

    def test_a_space_uses_plain_python_when_it_is_real(self):
        exe = "C:/Program Files/Python/python.exe"
        self.assertEqual(command.python(exe, which=lambda n: exe), "python")

    def test_a_space_is_quoted_when_python_is_the_store_alias(self):
        exe = "C:/Program Files/Python/python.exe"
        for found in (STORE, None):
            self.assertEqual(command.python(exe, which=lambda n: found), f'"{exe}"')


class PrintedCommandsTest(unittest.TestCase):
    def test_every_guide_names_the_interpreter_and_the_full_path(self):
        full = command.lore()
        self.assertIn("lore.py", full)
        for text in (guides.summary_steps("claude", "s"), guides.ORGANIZE_STEPS,
                     guides.INBOX_HINT, guides.PENDING_HINT, guides.after_seal("sessions/x"),
                     guides.bridge("claude", Path("/v")), hook.reminder_text("claude", "s")):
            self.assertIn(full, text)
            self.assertNotIn("python lore.py", text)

    @unittest.skipIf(" " in sys.executable, "covered by the space tests")
    def test_the_interpreter_is_the_one_running(self):
        self.assertTrue(command.lore("mesh").startswith(Path(sys.executable).as_posix() + " "))


if __name__ == "__main__":
    unittest.main()
