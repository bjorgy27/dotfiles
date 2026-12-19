#!/usr/bin/env python3
"""Tests for q_agent_steps.py (stdlib unittest): python3 -m unittest test_q_agent_steps"""

import os
import tempfile
import time
import unittest

import q_agent_steps as s


class Clean(unittest.TestCase):
    def test_plain_line_kept(self):
        self.assertEqual(s.clean("Patch is ready for both machines; testing the splitter."),
                         "Patch is ready for both machines; testing the splitter.")

    def test_timestamp_stripped(self):
        self.assertEqual(s.clean("14:31:24 design: header line"), "design: header line")

    def test_paths_cut_to_basename(self):
        self.assertEqual(s.clean("edited /home/bonzi/dotfiles/quickshell/QChatWidget.qml ok"), "edited QChatWidget.qml ok")
        self.assertNotIn("/home", s.clean("see ~/.config/q-voice/env now"))

    def test_secrets_dropped(self):
        for bad in ("export OPENAI_API_KEY now", "the gateway token is in place", "Bearer abc", "password reset"):
            self.assertEqual(s.clean(bad), "", bad)

    def test_assignments_and_long_tokens_redacted(self):
        out = s.clean("set FOO=bar1234 and id 9f568ba9456fc209e20f209402f39bf6 done")
        self.assertNotIn("bar1234", out)
        self.assertNotIn("9f568ba9456fc209e20f209402f39bf6", out)
        self.assertIn("FOO=…", out)

    def test_code_spans_with_commands_hidden(self):
        out = s.clean("ran `systemctl --user restart q-agents.service && journalctl -n 20` fine")
        self.assertNotIn("systemctl", out)

    def test_capped_one_line(self):
        out = s.clean("word " * 60 + "\nsecond line")
        self.assertLessEqual(len(out), s.MAX_CHARS)
        self.assertTrue(out.endswith("…"))
        self.assertNotIn("\n", out)

    def test_non_string(self):
        self.assertEqual(s.clean(None), "")


class Sources(unittest.TestCase):
    def test_last_paragraph(self):
        t = "First note.\n\nSecond note.\n\nPatch is ready; testing now."
        self.assertEqual(s.last_paragraph(t), "Patch is ready; testing now.")
        self.assertEqual(s.last_paragraph(""), "")

    def test_status_name_most_named_wins(self):
        task = ("may have left `/tmp/panel-blips.status`. Another agent writes /tmp/panel-headers.status. "
                "After each step append one line to `/tmp/panel-blips.status`.")
        self.assertEqual(s.status_name(task), "panel-blips")
        self.assertEqual(s.status_name("no file here"), "")
        self.assertEqual(s.status_name("/tmp/../etc/x.status"), "")

    def test_tool_verb(self):
        ev = [{"stream": "item", "data": {"kind": "tool", "name": "exec", "phase": "start",
                                           "title": "Exec cat ~/.secret"}}]
        self.assertEqual(s.tool_verb(ev), "running a command")
        ev[0]["data"]["phase"] = "end"
        self.assertEqual(s.tool_verb(ev), "")
        self.assertEqual(s.tool_verb([{"stream": "item", "data": {"kind": "tool", "name": "zzz", "phase": "start"}}]),
                         "using a tool")
        self.assertEqual(s.tool_verb(None), "")

    def test_status_file_rules(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "job.status")
            with open(p, "w") as fh:
                fh.write("10:00:00 start\n10:01:00 built the collector\n\n")
            line, at = s.read_status_line("job", int(time.time() * 1000), d)
            self.assertEqual(line, "10:01:00 built the collector")
            self.assertGreater(at, 0)
            old = time.time() - 3600
            os.utime(p, (old, old))
            self.assertEqual(s.read_status_line("job", int(time.time() * 1000), d), ("", 0))
            os.symlink(p, os.path.join(d, "link.status"))
            self.assertEqual(s.read_status_line("link", 0, d), ("", 0))
            self.assertEqual(s.read_status_line("missing", 0, d), ("", 0))


class Pick(unittest.TestCase):
    def test_newer_source_wins(self):
        a = s.Agent("k", 1)
        pick_now = 1_000_000
        s.pick(a, {"text": "Reading the hub code."}, "09:00 old status", pick_now - 50_000, pick_now)
        self.assertEqual(a.step, "Reading the hub code.")
        s.pick(a, {"text": "Reading the hub code."}, "09:02 built the parser", pick_now + 5_000, pick_now + 10_000)
        self.assertEqual(a.step, "built the parser")       # status line changed later than the unchanged note

    def test_falls_back_to_tool_kind(self):
        a = s.Agent("k", 1)
        ev = [{"stream": "item", "data": {"kind": "tool", "name": "web_fetch", "phase": "start"}}]
        s.pick(a, {"text": "", "events": ev}, "", 0, 5)
        self.assertEqual(a.step, "on the web")
        s.pick(a, None, "", 0, 6)
        self.assertEqual(a.step, "")

    def test_first_user_text(self):
        data = {"messages": [{"role": "user", "content": [{"type": "text", "text": "do /tmp/x.status"}]}]}
        self.assertEqual(s.first_user_text(data), "do /tmp/x.status")
        self.assertEqual(s.first_user_text({"messages": [{"role": "user", "content": "plain"}]}), "plain")


class Observe(unittest.TestCase):
    def test_observe_keeps_and_drops(self):
        st = s.Steps("openclaw")
        st.observe([("a", 1), ("b", 2)])
        st.agents["a"].step = "x"
        st.observe([("a", 1)])
        self.assertEqual(st.get("a"), ("x", 0))
        self.assertEqual(st.get("b"), ("", 0))
        st.observe([("a", 9)])                             # new run of the same session starts clean
        self.assertEqual(st.get("a"), ("", 0))


if __name__ == "__main__":
    unittest.main()
