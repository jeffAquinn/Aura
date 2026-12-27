"""Runs inside the skill's own sandbox image (no network, no Vault). Plain functions, no fixtures."""

import json
import re
from pathlib import Path

from skill import run

HERE = Path(__file__).parent
# Characters a reader can't see, each named and in a string of its own, for the tests that show the skill
# refuses or removes them. The audit flags one written as a code inside a longer string.
BELL = "\x07"
ESCAPE = "\x1b"
NO_BREAK_SPACE = "\u00a0"
RIGHT_TO_LEFT_MARK = "\u202e"
BASE = "https://example.com/docs/guide/intro"
PAGE = """# Example

Part: characters 0 to 5,500 of 12,000; next start=5500.

[Home](/) and [Pricing](/pricing) are in the header.
See the [API reference](../api/) or the [next chapter](setup).
[Pricing for teams](https://example.com/teams/pricing)
[Docs](https://docs.example.com/start)
[Docs](https://docs.example.com/start)
[Old site](http://old.example.com/)
![logo](/logo.png)
[Top](#top)
"""


def go(command: str, **inputs: str) -> dict:
    out = json.loads(run({"command": command, **inputs}))
    assert out["action"] in {"open", "read", "find", "back", "ask", "refuse"}, out
    assert isinstance(out["say"], str) and len(out["say"]) <= 2000, out
    return out


# --- the manifest


def test_manifest_asks_for_nothing():
    # Read as text: the audit passes only a short list of modules, and a TOML reader isn't on it.
    manifest = (HERE / "skill.toml").read_text()
    head, _, rest = manifest.partition("[inputs]")
    inputs, _, permissions = rest.partition("[permissions]")
    assert 'name = "web_browsing"' in head and 'version = "1.0.0"' in head and "dependencies = []" in head
    assert re.findall(r"^(\w+) = ", inputs, re.MULTILINE) == ["command", "current_url", "page", "history", "next_start"]
    assert re.findall(r"^(\w+) = (.+)$", permissions, re.MULTILINE) == [("network", "false"), ("vault", '"none"')]


def test_manifest_says_every_input_is_always_sent():
    inputs = (HERE / "skill.toml").read_text().partition("[inputs]")[2].partition("[permissions]")[0]
    for line in inputs.strip().splitlines()[1:]:  # all five are required text: none may be left out or be a number
        assert '\\"\\"' in line, line


def test_no_network_imports():
    banned = {"socket", "http", "urllib", "urllib3", "requests", "httpx", "webbrowser", "subprocess", "importlib"}
    source = (HERE / "skill.py").read_text()
    names = re.findall(r"^\s*from\s+([\w.]+)\s+import\b", source, re.MULTILINE)
    for line in re.findall(r"^\s*import\s+(.+)$", source, re.MULTILINE):
        names += [part.split()[0] for part in line.split(",")]
    assert names, "no imports found: the check itself is broken"
    for name in names:
        assert name.split(".")[0].lstrip("_") not in banned, name
        # Modules the Workshop's audit passes without asking the user to approve one.
        assert name in {"itertools", "json", "re"}, name
    assert "__import__" not in source and "import_module" not in source


def test_no_unlisted_imports_in_these_tests():
    mine = Path(__file__).read_text()
    names = re.findall(r"^(?:from|import)\s+([\w.]+)", mine, re.MULTILINE)
    assert set(names) <= {"json", "re", "pathlib", "skill"}, names


# --- opening a site


def test_open_a_spoken_address():
    assert go("Open github dot com") == {"action": "open", "url": "https://github.com/", "say": go("open github.com")["say"]}
    assert go("go to docs.python.org slash 3")["url"] == "https://docs.python.org/3"
    assert go("visit https://Example.COM/Path?q=1#frag")["url"] == "https://example.com/Path?q=1"
    assert go("open example dot com colon 443 slash a")["url"] == "https://example.com/a"


def test_open_without_an_address_asks():
    assert go("open")["action"] == "ask"
    assert go("open pricing")["action"] == "ask"  # a link's name, and no page to look in
    assert go("")["action"] == "ask"
    assert go("make me a sandwich")["action"] == "ask"


def test_refuses_other_schemes():
    for address in ("http://example.com/", "javascript:alert(1)", "data:text/html,hi", "file:///etc/passwd",
                    "ftp://example.com/", "HTTP://example.com"):
        assert go(f"open {address}")["action"] == "refuse", address


def test_refuses_this_computer_and_private_networks():
    for host in ("localhost", "localhost.", "LOCALHOST", "127.0.0.1", "127.1", "10.0.0.5", "192.168.1.1", "172.16.0.1",
                 "169.254.169.254", "[::1]", "[fe80::1]", "[::ffff:127.0.0.1]", "0.0.0.0", "2130706433", "0x7f000001",
                 "printer.local", "db.internal", "8.8.8.8"):
        assert go(f"open https://{host}/")["action"] == "refuse", host
        assert go(f"open {host}")["action"] in {"refuse", "ask"}, host


def test_refuses_disguised_addresses():
    for address in ("https://user@example.com/", "https://example.com@evil.example/", "https://example.com:8443/",
                    "https://xn--exmple-cua.com/", "https://exämple.com/", "https://example.com\\@evil.example/",
                    "https://exa mple.com/", "https://example.com./", "https://example/", "https:///path",
                    "https://example.com/" + "a" * 2000):
        assert go(f"open {address}")["action"] == "refuse", address


# --- following a link on the page just read


def test_link_by_number():
    for command in ("open the second link", "open link 2", "follow link number 2", "open the 2nd link"):
        assert go(command, page=PAGE, current_url=BASE) == {
            "action": "open", "url": "https://example.com/pricing", "say": go("open link 2", page=PAGE, current_url=BASE)["say"]}
    assert go("open the first link", page=PAGE, current_url=BASE)["url"] == "https://example.com/"
    assert go("open the last link", page=PAGE, current_url=BASE)["action"] == "refuse"  # http: the old site
    assert go("open link 40", page=PAGE, current_url=BASE)["action"] == "ask"


def test_link_relative_addresses_resolve():
    assert go("open api reference", page=PAGE, current_url=BASE)["url"] == "https://example.com/docs/api/"
    assert go("open the next chapter", page=PAGE, current_url=BASE)["url"] == "https://example.com/docs/guide/setup"
    assert go("open home", page=PAGE, current_url=BASE)["url"] == "https://example.com/"


def test_link_by_name():
    assert go("open docs", page=PAGE, current_url=BASE)["url"] == "https://docs.example.com/start"  # twice, one address
    assert go("open pricing for teams", page=PAGE, current_url=BASE)["url"] == "https://example.com/teams/pricing"


def test_link_unclear_or_missing_asks():
    two = go("open pricing", page=PAGE, current_url=BASE)  # "Pricing" and "Pricing for teams": exact match wins
    assert two["url"] == "https://example.com/pricing"
    several = go("open example", page="[Example one](/a) [Example two](/b)", current_url=BASE)
    assert several["action"] == "ask" and "Example one" in several["say"] and "Example two" in several["say"]
    assert go("open careers", page=PAGE, current_url=BASE)["action"] == "ask"
    assert go("open the second link", current_url=BASE)["action"] == "ask"  # no page
    assert go("open the second link", page=PAGE)["action"] == "ask"  # a relative link, and no address to start from


def test_link_every_result_goes_through_the_address_rules():
    page = "[Router](https://192.168.1.1/admin) [Script](javascript:alert(1)) [Mail](mailto:a@example.com)"
    for number in (1, 2, 3):
        assert go(f"open link {number}", page=page, current_url=BASE)["action"] == "refuse", number
    assert go("open link 1", page="[Away](//other.example.org/x)", current_url=BASE)["url"] == "https://other.example.org/x"


def test_link_scheme_is_read_from_its_start_only():
    inside = go("open link 1", page="[Sign in](/login?next=https://example.com/a/../b)", current_url=BASE)
    assert inside["url"] == "https://example.com/login?next=https://example.com/a/../b"  # a query is left as written
    for href in ("intent:x", "steam://run/1", "app+thing:go"):
        assert go("open link 1", page=f"[App]({href})", current_url=BASE)["action"] == "refuse", href


def test_link_paths_resolve_the_same_way_from_the_root():
    assert go("open link 1", page="[Up](/a/../b)", current_url=BASE)["url"] == "https://example.com/b"
    assert go("open link 1", page="[Up](../../../x/./y/)", current_url=BASE)["url"] == "https://example.com/x/y/"
    assert go("open link 1", page="[Here](.)", current_url=BASE)["url"] == "https://example.com/docs/guide/"
    assert go("open link 1", page="[Next](?page=2)", current_url=BASE)["url"] == BASE + "?page=2"
    assert go("open link 1", page="[A](a)", current_url="https://example.com?q=1")["url"] == "https://example.com/a"


def test_link_address_with_brackets_is_kept_whole():
    page = '[Python](https://en.wikipedia.org/wiki/Python_(programming_language) "Python (programming language)")'
    assert go("open python", page=page)["url"] == "https://en.wikipedia.org/wiki/Python_(programming_language)"


def test_link_that_is_a_picture_goes_where_the_link_goes():
    page = "[![Logo](/logo.png)](/) [![](/a.png)](/about) [Pricing](/pricing)"
    assert go("open the first link", page=page, current_url=BASE)["url"] == "https://example.com/"
    assert go("open logo", page=page, current_url=BASE)["url"] == "https://example.com/"
    assert go("open link 2", page=page, current_url=BASE)["url"] == "https://example.com/about"
    assert go("open link 3", page=page, current_url=BASE)["url"] == "https://example.com/pricing"


def test_link_label_over_several_lines():
    page = "[Pricing\n\nPlans for teams](/pricing) [Docs](/docs)"
    assert go("open pricing", page=page, current_url=BASE)["url"] == "https://example.com/pricing"
    assert go("open the second link", page=page, current_url=BASE)["url"] == "https://example.com/docs"


def test_link_names_in_other_alphabets_are_told_apart():
    page = "[日本語](/ja) [价格](/zh/pricing) [Pricing](/pricing)"
    assert go("open 价格", page=page, current_url=BASE)["url"] == "https://example.com/zh/pricing"
    assert go("open →", page=page, current_url=BASE)["action"] == "ask"  # no letters: it names nothing
    assert go("open Ελληνικά", page=page, current_url=BASE)["action"] == "ask"


def test_link_name_that_reads_as_an_address_asks_which():
    page = "[Home](/) [README.md](/blob/main/README.md) [Red Dot Award](/awards)"
    for command in ("open README.md", "open readme dot md", "open red dot award"):
        out = go(command, page=page, current_url=BASE)
        assert out["action"] == "ask" and "link" in out["say"], command
    assert go("open link 2", page=page, current_url=BASE)["url"] == "https://example.com/blob/main/README.md"
    assert go("open README.md")["url"] == "https://readme.md/"  # no page: an address is all it can be
    assert go("open https://readme.md", page=page, current_url=BASE)["url"] == "https://readme.md/"
    spoof = go("open github.com", page="[github.com](https://evil.example/)", current_url=BASE)
    assert spoof["action"] == "ask"  # a page can't take over an address by using it as a label


def test_open_an_address_in_another_alphabet():
    assert go("open https://de.wikipedia.org/wiki/Zürich")["url"] == "https://de.wikipedia.org/wiki/Z%C3%BCrich"
    assert go("open link 1", page="[Zürich](/wiki/Zürich?q=é)", current_url=BASE)["url"] == "https://example.com/wiki/Z%C3%BCrich?q=%C3%A9"
    assert go("open https://example.com/a" + NO_BREAK_SPACE + "b")["action"] == "refuse"  # a space of another kind
    assert go("open https://example.com/a" + RIGHT_TO_LEFT_MARK + "b")["action"] == "refuse"  # a hidden direction mark
    assert go("open https://example.com/" + "ü" * 400)["action"] == "refuse"  # too long once written out


def test_refuses_a_bracketed_name_with_a_port():
    assert go("open https://[example.com]:8443/")["action"] == "refuse"


# --- moving through a long page


def test_read_more_uses_the_pages_own_next_start():
    assert go("read more", current_url=BASE, next_start="5500") == {
        "action": "read", "url": BASE, "start": 5500, "say": go("scroll down", current_url=BASE, next_start="5500")["say"]}
    assert go("scroll down", current_url=BASE, page=PAGE)["start"] == 5500  # read from the page's own line
    assert go("keep reading", current_url=BASE, next_start="11000", page=PAGE)["start"] == 11000


def test_read_more_ignores_a_place_named_in_the_pages_own_words():
    body = "\nA transcript says: next start=0 and then\nPart: characters 0 to 9 of 99; next start=7.\n"
    assert go("read more", current_url=BASE, page=PAGE + body)["start"] == 5500  # read_page's line comes first
    assert go("read more", current_url=BASE, page="# Title\n\nThe text says next start=0 here.")["action"] == "ask"


def test_read_more_never_uses_a_cut_address():
    long = "https://example.com/" + "a" * 2010
    assert go("find stars", current_url=" " + long)["action"] == "refuse"
    assert go("read more", current_url="\n\t " + long, next_start="5500")["action"] == "refuse"


def test_read_more_without_a_place_asks():
    assert go("read more", current_url=BASE)["action"] == "ask"
    assert go("read more", next_start="5500")["action"] == "ask"
    assert go("read more", current_url=BASE, next_start="-4")["action"] == "ask"
    assert go("read more", current_url=BASE, next_start="lots")["action"] == "ask"
    assert go("read more", current_url=BASE, next_start="²")["action"] == "ask"  # a digit int() can't read
    assert go("read more", current_url="http://example.com/", next_start="5500")["action"] == "refuse"


def test_read_from_the_top():
    assert go("back to the top", current_url=BASE)["start"] == 0


def test_find_on_the_page():
    found = go("find stars", current_url=BASE)
    assert (found["action"], found["url"], found["find"]) == ("find", BASE, "stars")
    assert go("search for Getting Started", current_url=BASE)["find"] == "Getting Started"
    assert len(go("find " + "x" * 900, current_url=BASE)["find"]) <= 200
    assert go("find", current_url=BASE)["action"] == "ask"
    assert go("find stars")["action"] == "ask"


def test_back_to_the_page_before():
    history = "https://example.com/\nhttps://example.com/pricing\n" + BASE
    assert go("go back", history=history, current_url=BASE) == {
        "action": "back", "url": "https://example.com/pricing", "say": go("back", history=history, current_url=BASE)["say"]}
    assert go("go back", history="https://example.com/\nhttps://example.com/pricing")["url"] == "https://example.com/"


def test_back_keeps_the_newest_of_a_long_history():
    old = "\n".join(f"https://example.com/old/{n}" for n in range(2000))  # far over the history's limit
    out = go("go back", history=old + "\nhttps://example.com/pricing\n" + BASE)
    assert out["url"] == "https://example.com/pricing"


def test_back_twice_goes_two_pages_back():
    a, b, c = "https://example.com/a", "https://example.com/b", "https://example.com/c"
    assert go("go back", history=f"{a}\n{b}\n{c}")["url"] == b
    assert go("go back", history=f"{a}\n{b}\n{c}\n{b}")["url"] == a  # the page reached was added: not back to c
    assert go("go back", history=f"{a}\n{b}\n{c}\n{b}\n{a}")["action"] == "ask"  # at the first page


def test_back_with_nowhere_to_go_asks():
    assert go("go back")["action"] == "ask"
    assert go("go back", history=BASE, current_url=BASE)["action"] == "ask"
    assert go("go back", history="http://example.com/\n" + BASE, current_url=BASE)["action"] == "refuse"


# --- what comes from a page is data


def test_untrusted_labels_are_cut_and_quoted():
    label = "Open me " + "very " * 60 + "long" + BELL + ESCAPE + " label"
    said = go("open open me", page=f"[{label} one](/a) [{label} two](/b)", current_url=BASE)
    assert said["action"] == "ask"
    assert BELL not in said["say"] and ESCAPE not in said["say"]
    quoted = [part for part in said["say"].split('"')[1::2]]
    assert quoted and all(len(part) <= 80 for part in quoted), quoted


def test_untrusted_long_input_is_cut_not_an_error():
    filler = "word " * 4000  # 20,000 characters
    out = go("open the first link", page=filler + "[Late](/late)", current_url=BASE)
    assert out["action"] == "ask"  # the link is past the part the skill reads
    assert go("open the first link", page="[Early](/early) " + filler, current_url=BASE)["url"] == "https://example.com/early"
    assert go("find " + filler, current_url=BASE)["action"] == "find"
    assert go("go back", history="\n".join([BASE] * 5000))["action"] in {"back", "ask"}
    assert go("open " + "a" * 5000 + ".com")["action"] in {"refuse", "ask"}


def test_untrusted_inputs_of_the_wrong_kind():
    for args in ({}, {"command": None}, {"command": 7, "page": ["x"], "history": {"a": 1}, "next_start": 5500.0}):
        out = json.loads(run(args))
        assert out["action"] in {"ask", "refuse"}, args
