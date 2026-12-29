r"""Check MCP servers and how well a local model uses them.

Run without arguments for a menu, or give a command:
  mcp-check server markitdown
  mcp-check server markitdown --call convert_to_markdown --args '{"uri": "file:///C:/docs/a.pdf"}'
  mcp-check server --call generate_image --args '{"prompt": "a lighthouse"}' --save-dir out \
      -- comfyui-image-mcp
  mcp-check chat examples/chat-test/*.json --runs 5 --model qwen/qwen4-35b-a3b
  mcp-check validate examples/chat-test/*.json

Servers come from an mcpServers JSON file, LM Studio's ~/.lmstudio/mcp.json by default,
or from a command after "--". Models are reached through an OpenAI-compatible chat API,
LM Studio's at http://localhost:1234/v1 by default.

Requires the MCP Python SDK: pip install "mcp>=1.30,<2"
"""

import argparse
import asyncio
import base64
import glob
import hashlib
import json
import os
import re
import shutil
import stat
import statistics
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

INTRO = """\
Finds out whether a problem in a chat is the server, the model or the prompt.
It checks that an MCP server starts and its tools answer, then gives a local model
the same task several times and shows which checks each run passed."""

DEFAULT_CONFIG = "~/.lmstudio/mcp.json"
DEFAULT_BASE_URL = "http://localhost:1234/v1"
API_KEY_VARIABLE = "MCP_CHECK_API_KEY"
START_TIMEOUT = 120
DEFAULT_MAX_TOOL_CALLS = 20
GRID_MAX_RUNS = 12
TASK_KEYS = {"description", "system_prompt", "servers", "sandbox", "message",
             "max_tool_calls", "checks"}
CHECK_KEYS = {"required_tools", "forbidden_tools", "forbidden_arguments",
              "answer_matches", "min_links", "sandbox_unchanged"}
URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+")
SANDBOX = re.compile(r"\{sandbox(?::([^}]*))?\}")
ANSI = re.compile(r"\033\[[0-9;]*m")


class Problem(Exception):
    """Something the user has to fix, such as a missing file or a server not in the config."""


class RunError(Exception):
    """A run that could not finish: the API failed, or the model went past a limit."""


# --- Output ----------------------------------------------------------------------------

class Out:
    color = False
    unicode = False


BOX = {"h": "─", "v": "│", "top": "┌┬┐", "mid": "├┼┤", "bottom": "└┴┘"}
ASCII_BOX = {"h": "-", "v": "|", "top": "+++", "mid": "+++", "bottom": "+++"}


def setup_output():
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    Out.unicode = (sys.stdout.encoding or "").lower().replace("-", "").startswith("utf")
    Out.color = (sys.stdout.isatty() and "NO_COLOR" not in os.environ
                 and os.environ.get("TERM") != "dumb" and enable_ansi())


def enable_ansi():
    if sys.platform != "win32":
        return True
    # Older Windows consoles print escape codes as text until asked to interpret them
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-11)
    mode = ctypes.c_uint32()
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return False
    return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))


def paint(text, code):
    return f"\033[{code}m{text}\033[0m" if Out.color else text


def green(text):
    return paint(text, "32")


def red(text):
    return paint(text, "31")


def dim(text):
    return paint(text, "2")


def bold(text):
    return paint(text, "1")


def mark(ok):
    """A green tick, a red cross, or a dash for a check that did not apply."""
    if ok is None:
        return dim("–" if Out.unicode else "-")
    if ok:
        return green("✓" if Out.unicode else "v")
    return red("✗" if Out.unicode else "x")


def width(text):
    return len(ANSI.sub("", text))


def pad(text, size, align="<"):
    gap = max(size - width(text), 0)
    if align == "^":
        return " " * (gap // 2) + text + " " * (gap - gap // 2)
    return " " * gap + text if align == ">" else text + " " * gap


def shorten(text, size):
    if len(text) <= size:
        return text
    return text[:size - 1] + ("…" if Out.unicode else ".")


def plural(n, word):
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def screen_width():
    return shutil.get_terminal_size((100, 24)).columns


def table(header, rows, align, last_apart=False):
    """Print rows in a box, with a rule under the header and, optionally, above the last row."""
    box = BOX if Out.unicode else ASCII_BOX
    sizes = [max(width(cell) for cell in column) for column in zip(header, *rows)]

    def rule(ends):
        return ends[0] + ends[1].join(box["h"] * (size + 2) for size in sizes) + ends[2]

    def line(cells):
        return box["v"] + box["v"].join(
            f" {pad(cell, size, way)} " for cell, size, way in zip(cells, sizes, align)) + box["v"]

    out = [rule(box["top"]), line([bold(cell) for cell in header]), rule(box["mid"])]
    for i, row in enumerate(rows):
        if last_apart and i == len(rows) - 1:
            out.append(rule(box["mid"]))
        out.append(line(row))
    out.append(rule(box["bottom"]))
    print("\n".join("  " + text for text in out))


def step(ok, what, detail=""):
    print(f"  {mark(ok)} {pad(what, 24)} {dim(detail)}".rstrip())


# --- Servers ---------------------------------------------------------------------------

def read_servers(config):
    path = Path(config).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise Problem(f"cannot read {path}: {e.strerror or e}") from None
    except ValueError as e:
        raise Problem(f"{path} is not valid JSON: {e}") from None
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise Problem(f"{path} has no mcpServers object")
    return servers


def load_server(config, name):
    servers = read_servers(config)
    if name not in servers:
        raise Problem(f"{name!r} is not in {config}; it has {', '.join(servers) or 'no servers'}")
    entry = servers[name]
    if "command" not in entry:
        raise Problem(f"{name!r} is not a stdio server (it has no 'command')")
    return entry["command"], entry.get("args", []), entry.get("env")


def resolve(command):
    # On Windows, "npx" and similar are .cmd shims. Look for those explicitly:
    # shutil.which("npx") can return the extensionless Unix shell script that npm
    # installs alongside, which Windows cannot execute.
    if os.name != "nt" or Path(command).suffix:
        return command
    for ext in (".exe", ".cmd", ".bat"):
        found = shutil.which(command + ext)
        if found:
            return found
    return command


def is_error(result):
    # The SDK has exposed this as both isError and is_error across versions.
    return bool(getattr(result, "is_error", None) or getattr(result, "isError", False))


def leaves(error):
    # The MCP SDK runs each server in an anyio task group, which wraps an error raised
    # inside it, ours included, in an exception group
    inner = getattr(error, "exceptions", None)
    if isinstance(inner, (list, tuple)) and inner:
        for each in inner:
            yield from leaves(each)
    else:
        yield error


def explain(error, command=""):
    if isinstance(error, (asyncio.TimeoutError, TimeoutError)):
        return "no answer in time"
    if isinstance(error, FileNotFoundError):
        return f"command not found: {command}"
    text = str(error).strip()
    if "connection closed" in text.lower():
        return "the server stopped"
    return f"{type(error).__name__}: {text}" if text else type(error).__name__


# --- Server check ----------------------------------------------------------------------

def show_tools(tools, numbered=False):
    if not tools:
        return
    size = min(max(len(tool.name) for tool in tools), 32)
    room = max(screen_width() - size - 14, 20)
    for i, tool in enumerate(tools, 1):
        summary = (tool.description or "").strip().splitlines()
        number = f"{i:>2}  " if numbered else ""
        print(f"      {number}{pad(tool.name, size)}  {dim(shorten(summary[0] if summary else '', room))}")


def show_result(result, max_chars, save_dir):
    for i, block in enumerate(result.content):
        if block.type == "text":
            text = block.text.strip()
            for line in text[:max_chars].splitlines() or [""]:
                print(f"      {line}".rstrip())
            if len(text) > max_chars:
                print(dim(f"      … {len(text) - max_chars:,} more characters"))
        elif block.type == "image":
            raw = base64.b64decode(block.data)
            line = f"      [image] {block.mimeType}, {len(raw):,} bytes"
            if save_dir:
                ext = block.mimeType.split("/")[-1]
                path = Path(save_dir) / f"result-{int(time.time())}-{i}.{ext}"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                line += f", saved to {path}"
            print(line)
        else:
            print(f"      [{block.type}]")


async def check_server(label, command, args, env, opts, choose_call=None):
    """Start a server, list its tools and maybe call one, printing each step. True if all passed."""
    print(f"\n{bold('Server check')} · {label}\n")
    params = StdioServerParameters(command=resolve(command), args=args, env=env)
    stage, passed = "Started", True
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errlog:
        try:
            start = time.monotonic()
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    info = (await asyncio.wait_for(session.initialize(), START_TIMEOUT)).serverInfo
                    name = " ".join(part for part in (info.name, info.version) if part)
                    step(True, "Started", f"{name} · {time.monotonic() - start:.1f} s")
                    stage = "Listed its tools"
                    tools = (await session.list_tools()).tools
                    step(True, stage, plural(len(tools), "tool"))
                    show_tools(tools, numbered=bool(choose_call))
                    call, call_args = opts.call, opts.call_args
                    if choose_call:
                        call, call_args = await choose_call(tools)
                    if call:
                        stage = "Called the tool"
                        start = time.monotonic()
                        result = await asyncio.wait_for(session.call_tool(call, call_args), opts.timeout)
                        passed = not is_error(result)
                        step(passed, stage, f"{call} · {time.monotonic() - start:.1f} s"
                             + ("" if passed else " · the tool returned an error"))
                        show_result(result, opts.max_chars, opts.save_dir)
        except Exception as e:  # also a server that would not start, or stopped
            passed = False
            step(False, stage, explain(next(leaves(e)), command))
            errlog.seek(0)
            tail = errlog.read().strip().splitlines()[-10:]
            if tail:
                print(dim("      the server's last output:"))
                for line in tail:
                    print(f"      {line}")
    return passed


# --- Model test ------------------------------------------------------------------------

def read_task(path):
    """Return the task in a file, and what is wrong with it."""
    path = Path(path)
    try:
        task = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, [str(e)]
    if not isinstance(task, dict):
        return None, ["a task is a JSON object"]
    task["path"], task["dir"] = path, path.resolve().parent
    return task, validate(task)


def validate(task):
    # A misspelt check would otherwise be ignored, and every run would pass it
    base = task["dir"]
    problems = [f"unknown key {k!r}" for k in sorted(task.keys() - TASK_KEYS - {"path", "dir"})]
    if not isinstance(task.get("message"), str) or not task["message"].strip():
        problems.append("'message' must be the user's message")
    elif SANDBOX.search(task["message"]) and "sandbox" not in task:
        problems.append("'message' names {sandbox}, but the task has no 'sandbox'")
    servers = task.get("servers")
    if not isinstance(servers, list) or not servers or not all(isinstance(s, str) for s in servers):
        problems.append("'servers' must list the servers the task uses")
    if "system_prompt" in task and not (base / str(task["system_prompt"])).is_file():
        problems.append(f"system prompt {task['system_prompt']!r} not found")
    if "sandbox" in task and not (base / str(task["sandbox"])).is_dir():
        problems.append(f"sandbox folder {task['sandbox']!r} not found")
    limit = task.get("max_tool_calls", DEFAULT_MAX_TOOL_CALLS)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        problems.append("'max_tool_calls' must be a whole number above 0")
    checks = task.get("checks", {})
    if not isinstance(checks, dict):
        return problems + ["'checks' must be an object"]
    problems += [f"unknown check {k!r}" for k in sorted(checks.keys() - CHECK_KEYS)]
    for item in checks.get("answer_matches", []):
        pattern = item.get("pattern") if isinstance(item, dict) else item
        if not isinstance(pattern, str):
            problems.append(f"answer_matches {item!r}: give a pattern, or an object with "
                            "'pattern' and 'label'")
            continue
        try:
            re.compile(pattern)
        except re.error as e:
            problems.append(f"answer_matches {pattern!r}: {e}")
    if checks.get("sandbox_unchanged") and "sandbox" not in task:
        problems.append("'sandbox_unchanged' needs a 'sandbox'")
    return problems


def expand(patterns):
    # Windows shells hand wildcards over unexpanded
    paths = []
    for pattern in patterns:
        found = sorted(glob.glob(pattern)) if any(c in pattern for c in "*?[") else []
        paths += found or [pattern]
    return paths


def load_tasks(paths):
    tasks, problems = [], []
    for path in expand(paths):
        task, found = read_task(path)
        problems += [f"{path}: {p}" for p in found]
        tasks.append(task)
    if problems:
        raise Problem("the task files have problems; run mcp-check validate for details:\n    "
                      + "\n    ".join(problems))
    if not tasks:
        raise Problem("no task files given")
    return tasks


def api(opts, path, body=None):
    headers = {"Content-Type": "application/json"}
    if opts.api_key:
        headers["Authorization"] = f"Bearer {opts.api_key}"
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(opts.base_url.rstrip("/") + path, data=data,
                                     headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=opts.timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        raise RunError(f"{opts.base_url} answered {e.code}: {error_message(e)}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise RunError(f"no answer from {opts.base_url}: {getattr(e, 'reason', e)}") from None


def error_message(error):
    text = error.read().decode("utf-8", "replace").strip()
    try:
        detail = json.loads(text).get("error", text)
    except (ValueError, AttributeError):
        return text
    return detail.get("message", str(detail)) if isinstance(detail, dict) else str(detail)


def list_models(opts):
    try:
        models = [m["id"] for m in api(opts, "/models").get("data", [])]
    except RunError as e:
        raise Problem(f"{e}. Is the model server running?") from None
    # LM Studio lists its embedding models too; they cannot chat
    return [m for m in models if "embed" not in m.lower()]


def pick_model(opts):
    models = list_models(opts)
    if len(models) != 1:
        raise Problem("give --model; the API offers " + (", ".join(models) or "no chat models"))
    return models[0]


def as_function(tool):
    schema = dict(tool.inputSchema or {"type": "object", "properties": {}})
    schema.pop("$schema", None)
    return {"type": "function", "function": {
        "name": tool.name, "description": tool.description or "", "parameters": schema}}


def result_text(result):
    parts = []
    for block in result.content:
        if block.type == "text":
            parts.append(block.text)
        elif block.type == "resource" and getattr(block.resource, "text", None):
            parts.append(block.resource.text)
        else:
            # Images and binary resources cannot go back through the chat API as tool output
            parts.append(f"[{block.type}: {getattr(block, 'mimeType', None) or 'binary'}]")
    return "\n".join(parts)


def final_text(content):
    # A reasoning model can leave its thinking in the content, ahead of the answer
    return content.rsplit("</think>", 1)[-1].strip()


def make_sandbox(task):
    source = task["dir"] / task["sandbox"]
    target = Path(tempfile.mkdtemp(prefix="mcp-check-")) / source.name
    shutil.copytree(source, target)
    # copytree copies attributes too, and OneDrive marks its folders read-only, which
    # would stop the model writing there and stop the sandbox being deleted on Windows
    for path in [target, *target.rglob("*")]:
        path.chmod(path.stat().st_mode | stat.S_IWRITE)
    return target


def remove(folder):
    shutil.rmtree(folder, ignore_errors=True)
    if folder.exists():
        print(f"  could not remove {folder}", file=sys.stderr)


def fingerprint(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            if p.is_file() else "folder" for p in folder.rglob("*")}


async def start_servers(stack, task, opts, roots, cwd, errlog):
    sessions, functions = {}, []

    async def list_roots(context):
        return types.ListRootsResult(roots=roots)

    for name in task["servers"]:
        command, args, env = load_server(opts.config, name)
        params = StdioServerParameters(command=resolve(command), env=env, cwd=cwd,
                                       args=[*args, *opts.add_args.get(name, [])])
        read, write = await stack.enter_async_context(stdio_client(params, errlog=errlog))
        # Offering roots confines servers that honour them, such as the filesystem
        # server, to the sandbox instead of the folders in their configuration
        session = await stack.enter_async_context(
            ClientSession(read, write, list_roots_callback=list_roots if roots else None))
        await session.initialize()
        for tool in (await session.list_tools()).tools:
            if tool.name in sessions:
                raise RunError(f"two servers offer a tool named {tool.name!r}")
            sessions[tool.name] = session
            functions.append(as_function(tool))
    return sessions, functions


async def call_tool(sessions, call, record, opts):
    function = call.get("function") or {}
    name, args = function.get("name", ""), function.get("arguments") or "{}"
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            pass
    entry = {"tool": name, "arguments": args}
    record["tool_calls"].append(entry)
    if opts.verbose:
        print(dim(f"      {name} {json.dumps(args, ensure_ascii=False)[:300]}"), flush=True)
    if not isinstance(args, dict):
        return "Error: the arguments must be a JSON object."
    if name not in sessions:
        return f"Error: there is no tool named {name!r}."
    try:
        result = await asyncio.wait_for(sessions[name].call_tool(name, args), opts.timeout)
    except asyncio.TimeoutError:
        raise RunError(f"{name} did not answer within {opts.timeout:g}s") from None
    entry["error"] = is_error(result)
    return result_text(result)


async def run_once(task, opts, model, prompt, errlog):
    record = {"tool_calls": [], "answer": None, "failure": None,
              "context_tokens": 0, "completion_tokens": 0}
    sandbox = make_sandbox(task) if "sandbox" in task else None
    before = fingerprint(sandbox) if sandbox else None
    # Servers save some files where they run, e.g. Playwright's snapshot to a filename
    # the model gives; keep those out of the folder mcp-check was started from
    workdir = Path(tempfile.mkdtemp(prefix="mcp-check-cwd-"))
    message = task["message"]
    if sandbox:
        message = SANDBOX.sub(lambda m: str(sandbox / m.group(1)) if m.group(1)
                              else str(sandbox), message)
    messages = [{"role": "system", "content": prompt}] if prompt else []
    messages.append({"role": "user", "content": message})
    roots = [types.Root(uri=sandbox.as_uri(), name=sandbox.name)] if sandbox else []
    limit = task.get("max_tool_calls", DEFAULT_MAX_TOOL_CALLS)
    start = time.monotonic()
    try:
        async with AsyncExitStack() as stack:
            sessions, functions = await start_servers(stack, task, opts, roots, workdir, errlog)
            while record["answer"] is None:
                body = {"model": model, "messages": messages, "tools": functions}
                if opts.temperature is not None:
                    body["temperature"] = opts.temperature
                reply = await asyncio.to_thread(api, opts, "/chat/completions", body)
                usage = reply.get("usage") or {}
                record["context_tokens"] = max(record["context_tokens"],
                                               usage.get("prompt_tokens") or 0)
                record["completion_tokens"] += usage.get("completion_tokens") or 0
                said = reply["choices"][0]["message"]
                calls = said.get("tool_calls") or []
                messages.append({"role": "assistant", "content": said.get("content") or "",
                                 **({"tool_calls": calls} if calls else {})})
                if not calls:
                    record["answer"] = final_text(said.get("content") or "")
                for call in calls:
                    if len(record["tool_calls"]) == limit:
                        record["over_limit"] = True
                        raise RunError(f"still calling tools after {limit}, the task's limit")
                    messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                                     "content": await call_tool(sessions, call, record, opts)})
    except Exception as e:  # also a server that would not start, or failed mid-run
        errors = list(leaves(e))
        ours = [x for x in errors if isinstance(x, RunError)]
        record["failure"] = str(ours[0]) if ours else f"{type(errors[0]).__name__}: {errors[0]}"
    finally:
        record["seconds"] = round(time.monotonic() - start, 1)
        if sandbox:
            record["sandbox_changed"] = fingerprint(sandbox) != before
            remove(sandbox.parent)
        remove(workdir)
    record["messages"] = messages
    return record


def readable(pattern):
    """Show a simple answer pattern as text: app\\.py as app.py, a|b as "a or b"."""
    words = []
    for alternative in pattern.split("|"):
        text = alternative.replace("\\b", "").replace("\\.", ".")
        if re.search(r"[\\^$*+?()\[\]{}]", text):
            return pattern
        words.append(text)
    return " or ".join(words)


def evaluate(task, record):
    """Each check of a run, in the order shown: (what, True, False, or None if not checked)."""
    checks = task.get("checks", {})
    calls = record["tool_calls"]
    used = {c["tool"] for c in calls}
    answer = record["answer"]
    limit = task.get("max_tool_calls", DEFAULT_MAX_TOOL_CALLS)
    rows = [("Gave an answer", bool(answer) and record["failure"] is None),
            (f"Used at most {limit} tool calls", not record.get("over_limit"))]
    rows += [(f"Called {t}", t in used) for t in checks.get("required_tools", [])]
    rows += [(f"Did not call {t}", t not in used) for t in checks.get("forbidden_tools", [])]
    for tool, names in checks.get("forbidden_arguments", {}).items():
        for name in names:
            given = any(c["tool"] == tool and isinstance(c["arguments"], dict)
                        and name in c["arguments"] for c in calls)
            rows.append((f"Did not pass {name} to {tool}", not given))
    if checks.get("sandbox_unchanged"):
        rows.append(("Changed no files", None if "sandbox_changed" not in record
                     else not record["sandbox_changed"]))
    for item in checks.get("answer_matches", []):
        pattern, label = ((item["pattern"], item.get("label")) if isinstance(item, dict)
                          else (item, None))
        found = bool(re.search(pattern, answer, re.IGNORECASE)) if answer else None
        rows.append((f"Answer mentions {label or readable(pattern)}", found))
    if "min_links" in checks:
        need = checks["min_links"]
        rows.append((f"Answer has {need} or more links",
                     len(set(URL.findall(answer))) >= need if answer else None))
    return rows


def system_prompt(task, opts):
    if opts.no_system_prompt:
        return None, "none"
    if opts.system_prompt:
        path = Path(opts.system_prompt)
    elif "system_prompt" in task:
        path = Path(os.path.normpath(task["path"].parent / task["system_prompt"]))
    else:
        return None, "none"
    try:
        return path.read_text(encoding="utf-8").strip(), str(path)
    except OSError as e:
        raise Problem(f"cannot read the system prompt {path}: {e.strerror or e}") from None


def save(opts, task, n, record, model, prompt_name):
    out = Path(opts.out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"task": str(task["path"]), "model": model, "system_prompt": prompt_name,
              "run": n, **record}
    (out / f"{task['path'].stem}-run{n}.json").write_text(
        json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")


def tally(results):
    counted = [r for r in results if r is not None]
    if not counted:
        return mark(None)
    text = f"{sum(counted)}/{len(counted)}"
    return green(text) if all(counted) else red(text)


def show_grid(records):
    labels = [check["check"] for check in records[0]["checks"]]
    per_run = len(records) <= GRID_MAX_RUNS
    room = max(screen_width() - (4 * len(records) if per_run else 0) - 20, 24)
    header = ["Check"] + ([str(n) for n in range(1, len(records) + 1)] if per_run else [])
    header.append("Passed")
    rows = []
    for i, label in enumerate(labels):
        results = [r["checks"][i]["passed"] for r in records]
        rows.append([shorten(label, room)] + ([mark(r) for r in results] if per_run else [])
                    + [tally(results)])
    results = [r["passed"] for r in records]
    rows.append([bold("Run passed")] + ([mark(r) for r in results] if per_run else [])
                + [tally(results)])
    print()
    table(header, rows, ["<"] + ["^"] * (len(header) - 1), last_apart=True)


def median(values):
    value = statistics.median(values)
    return f"{value:g}" if value == int(value) else f"{value:.1f}"


async def run_task(task, opts, model, need):
    prompt, prompt_name = system_prompt(task, opts)
    print(f"\n{bold(task['path'].stem)}" + (f" · {task['description']}" if task.get("description") else ""))
    print(dim(f"  servers: {', '.join(task['servers'])} · system prompt: {prompt_name}"))
    if opts.out:
        Path(opts.out).mkdir(parents=True, exist_ok=True)
        log = Path(opts.out) / f"{task['path'].stem}-servers.log"
    else:
        log = os.devnull
    records = []
    with open(log, "a", encoding="utf-8") as errlog:
        for n in range(1, opts.runs + 1):
            # The result goes on the same line, unless tool calls are shown in between
            print(f"  Run {n} of {opts.runs}", end="\n" if opts.verbose else "  ", flush=True)
            record = await run_once(task, opts, model, prompt, errlog)
            rows = evaluate(task, record)
            record["checks"] = [{"check": what, "passed": ok} for what, ok in rows]
            record["passed"] = all(ok is not False for _, ok in rows)
            record["problems"] = ([record["failure"]] if record["failure"] else []) + [
                what for what, ok in rows if ok is False]
            records.append(record)
            ok = record["passed"]
            line = (f"{mark(ok)} {'passed' if ok else 'failed'} · "
                    f"{plural(len(record['tool_calls']), 'tool call')} · "
                    f"{record['context_tokens']:,} tokens · {record['seconds']:.0f} s")
            print(f"    {line}" if opts.verbose else line, flush=True)
            if opts.out:
                save(opts, task, n, record, model, prompt_name)
    show_grid(records)
    for n, record in enumerate(records, 1):
        if record["failure"]:
            print(f"  {dim(f'Run {n}:')} {record['failure']}")
    passed = sum(r["passed"] for r in records)
    calls = median([len(r["tool_calls"]) for r in records])
    print(f"\n  {mark(passed >= need)} {passed} of {plural(opts.runs, 'run')} passed · median "
          f"{calls} tool call{'' if calls == '1' else 's'} · up to "
          f"{max(r['context_tokens'] for r in records):,} tokens · median "
          f"{median([r['seconds'] for r in records])} s a run")
    return passed


def run_chat(paths, opts):
    tasks = load_tasks(paths)
    for name in {s for t in tasks for s in t["servers"]}:
        load_server(opts.config, name)  # stop now if one is missing
    model = opts.model or pick_model(opts)
    print(f"\n{bold('Model test')} · {model} at {opts.base_url}")
    need = opts.runs if opts.min_passes is None else opts.min_passes
    results = [(task, asyncio.run(run_task(task, opts, model, need))) for task in tasks]
    if len(results) > 1:
        print(f"\n{bold('Summary')}\n")
        table(["Task", "Runs passed"],
              [[task["path"].stem, f"{mark(passed >= need)} {passed} of {opts.runs}"]
               for task, passed in results], ["<", "<"])
    return 0 if all(passed >= need for _, passed in results) else 1


def run_validate(paths):
    bad = False
    for path in expand(paths):
        task, found = read_task(path)
        bad = bad or bool(found)
        detail = "" if found else dim(f"  {task.get('description', '')}")
        print(f"  {mark(not found)} {path}{detail}")
        for problem in found:
            print(f"      {problem}")
    return 1 if bad else 0


# --- Menu ------------------------------------------------------------------------------

def ask(prompt, default=""):
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        raise KeyboardInterrupt from None
    return answer or default


def ask_number(prompt, count):
    answer = ask(prompt)
    if not answer.isdigit() or not 1 <= int(answer) <= count:
        raise Problem(f"choose a number from 1 to {count}")
    return int(answer) - 1


async def choose_call(tools):
    """Ask which tool to call, then each of its arguments."""
    if not tools:
        return None, {}
    while True:
        answer = await asyncio.to_thread(ask, "\nCall a tool? Its number, or Enter to skip")
        if not answer:
            return None, {}
        if answer.isdigit() and 1 <= int(answer) <= len(tools):
            break
        print(f"  Choose a number from 1 to {len(tools)}.")
    tool = tools[int(answer) - 1]
    schema = tool.inputSchema or {}
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    args = {}
    for name in sorted(properties, key=lambda n: n not in required):
        spec = properties[name]
        kind = spec.get("type", "value")
        kind = "/".join(kind) if isinstance(kind, list) else kind
        description = (spec.get("description") or "").strip().splitlines()
        if description:
            print(dim(f"  {description[0]}"))
        while True:
            value = await asyncio.to_thread(
                ask, f"  {name} ({kind}{', required' if name in required else ', Enter to skip'})")
            if value or name not in required:
                break
        if value:
            try:
                args[name] = value if kind == "string" else json.loads(value)
            except ValueError:
                args[name] = value
    return tool.name, args


def menu_server():
    config = ask("Server config file", DEFAULT_CONFIG)
    servers = read_servers(config)
    if not servers:
        raise Problem(f"{config} lists no servers")
    names = list(servers)
    size = max(len(name) for name in names)
    print()
    for i, name in enumerate(names, 1):
        entry = servers[name]
        what = " ".join([Path(str(entry.get("command", "?"))).name, *map(str, entry.get("args", []))])
        print(f"  {i:>2}  {pad(name, size)}  {dim(shorten(what, max(screen_width() - size - 10, 20)))}")
    name = names[ask_number("\nWhich server? Its number", len(names))]
    command, args, env = load_server(config, name)
    opts = argparse.Namespace(call=None, call_args={}, timeout=900, max_chars=2000, save_dir=None)
    asyncio.run(check_server(name, command, args, env, opts, choose_call=choose_call))


def choose_tasks():
    default = "examples/chat-test" if Path("examples/chat-test").is_dir() else ""
    where = ask("Task file or folder", default)
    if not where:
        raise Problem("give a task file or a folder of them")
    path = Path(where).expanduser()
    if path.is_file():
        return [str(path)]
    files = sorted(path.glob("*.json"))
    if not files:
        raise Problem(f"no task files in {path}")
    size = max(len(f.stem) for f in files)
    print()
    for i, file in enumerate(files, 1):
        task, _ = read_task(file)
        description = task.get("description", "") if task else ""
        print(f"  {i:>2}  {pad(file.stem, size)}  {dim(description)}")
    answer = ask("\nWhich tasks? Numbers such as 1,3, or Enter for all")
    if not answer:
        return [str(f) for f in files]
    picked = []
    for part in answer.replace(" ", "").split(","):
        if not part.isdigit() or not 1 <= int(part) <= len(files):
            raise Problem(f"choose numbers from 1 to {len(files)}")
        picked.append(str(files[int(part) - 1]))
    return picked


def menu_chat():
    paths = choose_tasks()
    opts = chat_defaults()
    models = list_models(opts)
    if not models:
        raise Problem(f"{opts.base_url} offers no chat models")
    if len(models) == 1:
        opts.model = models[0]
        print(f"\nModel: {opts.model}")
    else:
        print()
        for i, model in enumerate(models, 1):
            print(f"  {i:>2}  {model}")
        opts.model = models[ask_number("\nWhich model? Its number", len(models))]
    runs = ask("Runs of each task", "3")
    if not runs.isdigit() or int(runs) < 1:
        raise Problem("the number of runs must be a whole number above 0")
    opts.runs = int(runs)
    opts.system_prompt = ask("System prompt file, or Enter for none") or None
    run_chat(paths, opts)


def menu_validate():
    paths = choose_tasks()
    print()
    run_validate(paths)


def menu():
    print(f"\n{bold('mcp-check')}\n{INTRO}")
    choices = {"1": ("Check a server", "start it, list its tools, call one", menu_server),
               "2": ("Test a model", "run tasks several times, check each run", menu_chat),
               "3": ("Check task files", "validate tasks without a model", menu_validate)}
    while True:
        print()
        for key, (name, what, _) in choices.items():
            print(f"  {bold(key)}  {pad(name, 18)}{dim(what)}")
        print(f"  {bold('q')}  Quit")
        try:
            answer = ask("\nChoose").lower()
        except KeyboardInterrupt:
            print()
            return 0
        if answer in ("q", "quit", "exit"):
            return 0
        if answer not in choices:
            continue
        try:
            choices[answer][2]()
        except Problem as e:
            print(f"\n  {mark(False)} {e}")
        except KeyboardInterrupt:
            print(f"\n  {dim('stopped')}")


# --- Command line ----------------------------------------------------------------------

def chat_defaults():
    return argparse.Namespace(
        runs=3, config=DEFAULT_CONFIG, base_url=DEFAULT_BASE_URL, model=None,
        system_prompt=None, no_system_prompt=False, temperature=None, add_args={},
        min_passes=None, timeout=600, out=None, verbose=False,
        api_key=os.environ.get(API_KEY_VARIABLE))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="mcp-check", formatter_class=argparse.RawDescriptionHelpFormatter,
        description=INTRO + "\n\nRun it without a command for a menu.",
        epilog="examples:\n" + __doc__.split("Run without arguments for a menu, or give a "
                                             "command:\n", 1)[1].split("\n\n", 1)[0])
    commands = parser.add_subparsers(dest="action", metavar="COMMAND")

    server = commands.add_parser(
        "server", help="start a server, list its tools and optionally call one",
        description="Start an MCP server, list its tools and optionally call one. Name a "
                    "server in --config, or put its command after --.",
        usage="mcp-check server [NAME] [options] [-- COMMAND ARGS...]")
    server.add_argument("name", nargs="?", help="server name in --config")
    server.add_argument("--config", default=DEFAULT_CONFIG,
                        help="JSON file with an mcpServers object (default: LM Studio's)")
    server.add_argument("--call", metavar="TOOL", help="tool to call after listing the tools")
    server.add_argument("--args", default="{}", help="the call's arguments as a JSON object")
    server.add_argument("--timeout", type=float, default=900, help="seconds allowed for the call")
    server.add_argument("--max-chars", type=int, default=2000, help="text shown of each result")
    server.add_argument("--save-dir", metavar="DIR", help="save images the tool returns here")

    chat = commands.add_parser(
        "chat", help="give a model tasks several times and check each run",
        description="Give a model each task several times, with the MCP servers it needs, "
                    f"and check each run. The API key, if the API needs one, is read from "
                    f"{API_KEY_VARIABLE}.")
    chat.add_argument("tasks", nargs="+", metavar="TASK", help="task JSON files")
    chat.add_argument("--runs", type=int, default=3, help="runs of each task (default 3)")
    chat.add_argument("--config", default=DEFAULT_CONFIG,
                      help="JSON file with an mcpServers object (default: LM Studio's)")
    chat.add_argument("--base-url", default=DEFAULT_BASE_URL,
                      help="OpenAI-compatible API (default: LM Studio's)")
    chat.add_argument("--model", help="model to use; needed when the API offers several")
    prompt = chat.add_mutually_exclusive_group()
    prompt.add_argument("--system-prompt", metavar="FILE", help="use this instead of the task's")
    prompt.add_argument("--no-system-prompt", action="store_true", help="run without one")
    chat.add_argument("--temperature", type=float, help="sampling temperature to send")
    chat.add_argument("--add-arg", action="append", default=[], metavar="SERVER=ARG",
                      help="append ARG to a server's command, e.g. playwright=--headless")
    chat.add_argument("--min-passes", type=int,
                      help="runs of each task that must pass for exit status 0 (default: all)")
    chat.add_argument("--timeout", type=float, default=600,
                      help="seconds allowed for each model reply and tool call")
    chat.add_argument("--out", metavar="DIR", help="save each run's transcript and the servers' logs")
    chat.add_argument("--verbose", "-v", action="store_true", help="show each tool call")

    check = commands.add_parser("validate", help="check task files without running a model",
                                description="Check task files without running a model.")
    check.add_argument("tasks", nargs="+", metavar="TASK", help="task JSON files")
    return parser


def run_command(parser, argv):
    command = []
    if argv[:1] == ["server"] and "--" in argv:
        split = argv.index("--")
        argv, command = argv[:split], argv[split + 1:]
    opts = parser.parse_args(argv)
    if opts.action == "server":
        if command:
            label, (cmd, args, env) = " ".join(command), (command[0], command[1:], None)
        elif opts.name:
            label, (cmd, args, env) = opts.name, load_server(opts.config, opts.name)
        else:
            parser.error("server: name a server in --config, or put its command after --")
        try:
            opts.call_args = json.loads(opts.args)
        except ValueError as e:
            parser.error(f"--args is not JSON: {e}")
        return 0 if asyncio.run(check_server(label, cmd, args, env, opts)) else 1
    if opts.action == "chat":
        opts.add_args = {}
        for item in opts.add_arg:
            server, sep, arg = item.partition("=")
            if not sep:
                parser.error(f"--add-arg takes SERVER=ARG, not {item!r}")
            opts.add_args.setdefault(server, []).append(arg)
        opts.api_key = os.environ.get(API_KEY_VARIABLE)
        return run_chat(opts.tasks, opts)
    return run_validate(opts.tasks)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    setup_output()
    parser = build_parser()
    if not argv:
        if sys.stdin.isatty() and sys.stdout.isatty():
            sys.exit(menu())
        parser.print_help()
        sys.exit(2)
    try:
        sys.exit(run_command(parser, argv))
    except Problem as e:
        print(f"  {mark(False)} {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        print(f"\n  {dim('stopped')}")
        sys.exit(130)


if __name__ == "__main__":
    main()
