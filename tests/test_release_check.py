"""The release check, tried on a small made up app with a pretend model that gets worse when its prompt does."""

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

TOOL = Path(__file__).parents[1] / "release_check" / "check.py"
spec = importlib.util.spec_from_file_location("release_check_tool", TOOL)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

# The pretend model reads the prompt. "wrong N" makes it misread the first N messages.
APP = '''
import json, re
from pathlib import Path
from types import SimpleNamespace
HERE = Path(__file__).resolve().parents[1]
MODEL = "pretend"

class Failure(Exception):
    def __init__(self, status, wait=None):
        super().__init__("secret-key-123 was refused")
        self.status_code = status
        self.response = SimpleNamespace(headers={"retry-after": wait} if wait else {})

def client():
    if (HERE / "no-key").exists():
        return None
    def create(**request):
        log = HERE / "calls"
        n = len(log.read_text()) if log.exists() else 0
        log.write_text("x" * (n + 1))
        plan = HERE / "failures.json"
        if plan.exists():
            waiting = json.loads(plan.read_text())
            if waiting:
                first = waiting.pop(0)
                plan.write_text(json.dumps(waiting))
                if first:
                    raise Failure(*first)
        prompt, message = (m["content"] for m in request["messages"])
        number = int(message.split()[-1])
        wrong = int(re.search(r"wrong (\\d+)", prompt).group(1))
        text = "not json" if "broken" in prompt else json.dumps({"n": -1 if number < wrong else number, "kind": "a"})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

def answer(client, message):
    prompt = (HERE / "prompt.txt").read_text()
    for _ in range(2):
        reply = client.chat.completions.create(model=MODEL, messages=[
            {"role": "system", "content": prompt}, {"role": "user", "content": message}])
        try:
            return json.loads(reply.choices[0].message.content)
        except ValueError:
            pass
    raise RuntimeError("no json")
'''


class Copy:
    """One version of the made up app."""

    def __init__(self, root):
        self.root, self.files = root, root / "release_check"

    def prompt(self, text):
        (self.root / "prompt.txt").write_text(text)

    @property
    def calls(self):
        log = self.root / "calls"
        return len(log.read_text()) if log.exists() else 0

    def json(self, name, change=None):
        path = self.files / name
        data = json.loads(path.read_text())
        if change:
            change(data)
            path.write_text(json.dumps(data))
        return data


@pytest.fixture
def main(tmp_path, monkeypatch):
    """50 cases with 2 fields each make 100 checks, so one wrong field is one point."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(check.time, "sleep", lambda seconds: None)
    copy = Copy(tmp_path / "main")
    copy.files.mkdir(parents=True)
    (copy.files / "app.py").write_text(APP)
    cases = [{"id": i + 1, "message": f"message {i}", "expected": {"n": i, "kind": "a"}} for i in range(50)]
    (copy.files / "cases.json").write_text(json.dumps({"labels_checked": True, "fields": ["n", "kind"],
                                                       "cases": cases}))
    copy.prompt("wrong 3")
    assert run("approve", copy) == 0
    (copy.root / "calls").unlink()
    return copy


@pytest.fixture
def change(main, tmp_path):
    shutil.copytree(main.root, tmp_path / "change")
    return Copy(tmp_path / "change")


def run(command, change, base=None, *more):
    where = ["--change", str(change.root)] + (["--base", str(base.root)] if base else [])
    return check.main([command, *where, "--pause", "0", *more])


@pytest.mark.parametrize(("wrong", "result"), [(5, 0), (6, 1), (10, 1)])
def test_breaking_one_field_is_blocked_even_when_the_total_barely_moves(main, change, wrong, result, capsys):
    """With 7 fields, 7 more wrong answers are only 2 points of the total. A real worse prompt passed that way."""
    def widen(cases):
        cases["fields"] += [f"extra{i}" for i in range(5)]
        for case in cases["cases"]:
            case["expected"].update({f"extra{i}": None for i in range(5)})
    for copy in (main, change):
        copy.json("cases.json", widen)
        assert run("approve", copy) == 0
    change.prompt(f"new wrong {wrong}")
    capsys.readouterr()
    assert run("check", change, main) == result
    said = capsys.readouterr().out
    assert ("`n` lost" in said) == ("BLOCKED" in said) == bool(result)


def test_an_unrelated_change_passes_without_calling_the_model(main, change):
    (change.root / "readme.txt").write_text("hello")
    (change.root / "no-key").touch()  # so a pull request from a fork passes too
    assert run("check", change, main) == 0
    assert change.calls == 0


@pytest.mark.parametrize(("wrong", "result"), [(0, 0), (3, 0), (5, 0), (6, 1), (20, 1)])
def test_a_drop_of_more_than_2_points_is_blocked(main, change, wrong, result, capsys):
    change.prompt(f"new wrong {wrong}")
    assert run("check", change, main) == result
    said = capsys.readouterr().out
    assert "97.0%" in said and f"{100 - wrong}.0%" in said
    assert ("BLOCKED" in said) == bool(result)


def test_a_change_cannot_lower_its_own_bar(main, change):
    change.prompt("new wrong 20")
    assert run("approve", change) == 0  # writes its own, lower, approved score
    assert run("check", change, main) == 1


def test_a_change_cannot_bring_easier_cases_or_forged_replies(main, change):
    change.prompt("new wrong 20")
    assert run("approve", change) == 0
    change.json("approved.json", lambda d: d["replies"].update(dict.fromkeys(d["replies"], '{"n": 0, "kind": "a"}')))
    before = change.calls
    (change.files / "check-cache.json").unlink()
    change.json("cases.json", lambda d: [c["expected"].update(n=-1) for c in d["cases"][:20]])
    assert run("approve", change) == 0  # its own exam says 100%
    assert run("check", change, main) == 1
    assert change.calls > before


def test_a_change_cannot_bring_its_own_cache_of_replies(main, change, tmp_path):
    """GitHub keeps the cache outside the code, so a cache file in the pull request is never read."""
    change.prompt("new wrong 20")
    assert run("check", change, main) == 1
    change.json("check-cache.json", lambda d: d.update(dict.fromkeys(d, '{"n": 0, "kind": "a"}')))
    before = change.calls
    assert run("check", change, main, "--cache", str(tmp_path / "outside.json")) == 1
    assert change.calls == before + 50


def test_a_change_cannot_remove_the_approved_score(main, change, capsys):
    (change.files / "approved.json").unlink()
    assert run("check", change, main) == 1
    assert "approved.json" in capsys.readouterr().out


def test_new_cases_need_a_new_approved_score(main, change, capsys):
    change.json("cases.json", lambda d: d["cases"].append({"id": 51, "message": "message 50",
                                                           "expected": {"n": 50, "kind": "a"}}))
    assert run("check", change, main) == 1
    assert "approve" in capsys.readouterr().out
    assert run("approve", change) == 0
    assert run("check", change, main) == 0


def test_the_first_pull_request_is_checked_against_itself(main, tmp_path):
    empty = Copy(tmp_path / "empty")
    empty.files.mkdir(parents=True)
    assert run("check", main, empty) == 0
    main.prompt("new wrong 20")
    assert run("check", main, empty) == 1


def test_labels_must_be_checked_by_a_person_first(main, capsys):
    main.json("cases.json", lambda d: d.update(labels_checked=False))
    assert run("approve", main) == 1
    assert "label" in capsys.readouterr().out


def test_unreadable_replies_count_as_wrong_not_as_a_crash(main, change):
    change.prompt("broken wrong 0")
    assert run("check", change, main) == 1
    assert change.calls == 100  # the app asks twice, and the second try is a real one


def test_without_a_key_a_changed_prompt_stays_blocked(main, change, capsys):
    change.prompt("new wrong 0")
    (change.root / "no-key").touch()
    assert run("check", change, main) == 2
    assert "key" in capsys.readouterr().out


def fail(copy, *plan):
    (copy.root / "failures.json").write_text(json.dumps(plan))


def test_a_short_rate_limit_is_waited_out(main, change):
    change.prompt("new wrong 0")
    fail(change, [429, "7"], [503])
    assert run("check", change, main) == 0


def test_an_unfinished_run_blocks_and_keeps_what_it_has(main, change, capsys):
    change.prompt("new wrong 0")
    fail(change, *[None] * 10, [429, "3600"])
    assert run("check", change, main) == 2
    said = capsys.readouterr().out
    assert "secret-key-123" not in said
    assert "60 minutes" in said
    assert change.calls == 11
    assert run("check", change, main) == 0
    assert change.calls == 51  # only the 40 that were missing


def test_a_refused_key_is_not_a_quality_score(main, change, capsys):
    change.prompt("new wrong 0")
    fail(change, [401])
    assert run("check", change, main) == 2
    said = capsys.readouterr().out
    assert "401" in said and "secret-key-123" not in said


def test_the_app_cannot_hide_an_unfinished_run(main, change):
    """An app that swallows errors must not turn an outage into a pass or a low score."""
    app = change.files / "app.py"
    app.write_text(app.read_text() + '''
real = answer
def answer(client, message):
    try:
        return real(client, message)
    except Exception:
        return {"n": int(message.split()[-1]), "kind": "a"}
''')
    change.prompt("new wrong 0")
    fail(change, [401])
    assert run("check", change, main) == 2


def test_the_report_names_what_got_worse_and_escapes_model_text(main, change, tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    app = change.files / "app.py"
    app.write_text(app.read_text().replace('-1 if number', '"`<img src=x>|\\n::error::" if number'))
    change.prompt("new wrong 7")
    assert run("check", change, main) == 1
    said = summary.read_text()
    assert "case 7" in said and "case 8" not in said
    assert "<img" not in said and "\n::error" not in said


def test_the_new_result_can_be_saved_for_approval(main, change, tmp_path):
    change.prompt("new wrong 1")
    out = tmp_path / "new.json"
    assert run("check", change, main, "--save", str(out)) == 0
    saved = json.loads(out.read_text())
    assert (saved["correct"], saved["total"], len(saved["replies"])) == (99, 100, 50)
    shutil.copy(out, change.files / "approved.json")
    calls = change.calls
    (change.files / "check-cache.json").unlink()
    assert run("check", change, change) == 0
    assert change.calls == calls  # once approved, the next pull request is free


def test_noise_asks_again_instead_of_reusing_replies(main, capsys):
    assert run("noise", main, None, "--times", "3", "--first", "12") == 0
    assert main.calls == 24  # the first round reuses the approved replies
    assert "0.0 points" in capsys.readouterr().out


def test_reports_print_on_an_old_windows_screen():
    check.shown("₹80 लाख फ्लैट").encode("cp1252")


@pytest.mark.parametrize(("got", "want", "same"), [
    (None, None, True), ("unknown", None, True), (5, None, False), (0, None, False), ("Buy", "buy", True),
    (4500000.0, 4500000, True), (4400000, 4500000, False), (0.0, 0, True), (None, 0, False), (True, 1, False),
    ("x", 3, False), ("unknown", "unknown", True), (None, "unknown", False)])
def test_how_answers_are_marked(got, want, same):
    assert check.same(got, want) is same
