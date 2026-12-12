---
name: security-controls
description: Lists the Aura security controls a diff touches, with file and line, the gaps (no test changed, a dangerous call, a possible secret), and whether Aura's architect review is required. Use at Review on any diff, and before tagging.
---

# Security controls

Claude Code version of Aura's `security_controls` skill (v1.2.0): loop stage 6, Review (`docs/workflow-loop.md`). A fixed catalog is matched against the diff's added lines and paths. It lists what applies and what evidence is missing; the reviewer and the user judge. Test files are left out of the matching: a test may mock anything. A diff over 64,000 characters isn't reviewed: ask for it in parts. Up to ten places are listed per control.

## The catalog

| Control | Looked for in added lines or paths | Architect review |
|---|---|---|
| Running programs | `subprocess`, `os.system`, `os.popen`, `os.exec…`, `os.spawn…`, `shell=True`, `Process()`, `NSTask` | no |
| File paths and links | `O_NOFOLLOW`, `os.open`/`replace`/`rename`/`unlink`/`symlink`/`readlink`/`chmod`, `shutil.rmtree`/`copytree`/`move`, `.unlink(`, `.rename(`, `.symlink_to(`, `.resolve(`, `tarfile`, `zipfile`, `extractall(` | no |
| Network egress | `requests.`, `httpx.`, `urllib.`, `aiohttp.`, `socket.`, a URL, `URLSession`, `curl`, `--network` | no |
| Secrets and tokens | the words token, secret, password, api key, credential | no |
| Security Governor, approvals, the Integrity Rule | a path under `governor/`, or with `approval` or `integrity` in it; the phrases "security governor", "approval card", "integrity rule", "default(s) to deny" | **yes** |
| Keychain | `keychain`, `SecItem…`, `kSec…` | **yes** |
| Sandbox and container mounts | a file named `sandbox…` or `container…`, `developer/engines.py`; `mount(s)`, `--mount`, `read_only`, `docker`, `podman`, `container.run` | **yes** |
| Tool permissions, connections, macOS grants | a file named `connection…`; `allowedTools`, `disallowedTools`, `--permission-mode`, `dontAsk`, `CGRequest…Access`, `CGPreflight…Access`, `mcp__…` | **yes** |
| Dynamic code | `eval(`, `exec(`, `pickle.`, `yaml.load(`, `marshal.load(s)(`, `__import__(` | no |
| Server routes and authentication | `@app.get(`/`post(`…, `APIRouter`, `authorization` | no |

## Gaps to report

- A control is touched and the diff changes no test file.
- A dangerous call in any added line: `eval(`, `exec(`, `pickle.load(s)`, `yaml.load(`, `marshal.load(s)`, `shell=True`.
- A possible secret value in any added line, from the list `diff-scope-review` uses: a private key block, a GitHub, Slack or GitLab token, a Tavily key, an AWS access key, an `sk-…` API key, a `Bearer` token, or a labelled value of 12 or more characters that isn't a placeholder. Give its kind, file and line. Never quote it.

## Output

```
# Security review
<n> changed files; <m> test files.
- <control>: path:line, path:line
## Gaps
- …
Aura's architect review is required before this is tagged.   (when any control marked yes is touched)
```
