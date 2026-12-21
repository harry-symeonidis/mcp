"""Test a model's tool use: run a task against MCP servers several times and check
what the model did.

The model is reached through an OpenAI-compatible chat API, such as LM Studio's or
Ollama's, and the servers come from an mcpServers JSON file, as in mcp_smoke_test.py.
A task is a JSON file with the user's message, the servers it needs, optionally a system
prompt, and the checks a run must pass; examples/chat-test/ in this repository has examples.

Examples:
  python mcp_chat_test.py ../examples/chat-test/documents.json
  python mcp_chat_test.py ../examples/chat-test/web-research.json --runs 5 \
      --add-arg playwright=--headless
  python mcp_chat_test.py ../examples/chat-test/files.json --system-prompt my-prompt.md \
      --out results
  python mcp_chat_test.py task.json --base-url http://localhost:11434/v1 --model qwen3:14b
  python mcp_chat_test.py --validate ../examples/chat-test/*.json

Requires the MCP Python SDK: pip install "mcp>=1.20,<2"
"""

import argparse
import asyncio
import glob
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from mcp_smoke_test import is_error, load_server, resolve

TASK_KEYS = {"description", "system_prompt", "servers", "sandbox", "message",
             "max_tool_calls", "checks"}
CHECK_KEYS = {"required_tools", "forbidden_tools", "forbidden_arguments",
              "answer_matches", "min_links", "sandbox_unchanged"}
DEFAULT_MAX_TOOL_CALLS = 20
URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+")
SANDBOX = re.compile(r"\{sandbox(?::([^}]*))?\}")


class RunError(Exception):
    """A run that could not finish: the API failed, or the model went past a limit."""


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
    for pattern in checks.get("answer_matches", []):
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


def pick_model(opts):
    try:
        models = [m["id"] for m in api(opts, "/models").get("data", [])]
    except RunError as e:
        sys.exit(str(e))
    if len(models) != 1:
        sys.exit("give --model; the API offers: " + (", ".join(models) or "no models"))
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


def leaves(error):
    # The MCP SDK runs each server in an anyio task group, which wraps an error raised
    # inside it, ours included, in an exception group
    inner = getattr(error, "exceptions", None)
    if isinstance(inner, (list, tuple)) and inner:
        for each in inner:
            yield from leaves(each)
    else:
        yield error


def final_text(content):
    # A reasoning model can leave its thinking in the content, ahead of the answer
    return content.rsplit("</think>", 1)[-1].strip()


def make_sandbox(task):
    source = task["dir"] / task["sandbox"]
    target = Path(tempfile.mkdtemp(prefix="mcp-chat-test-")) / source.name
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
        print(f"    {name} {json.dumps(args, ensure_ascii=False)[:300]}", flush=True)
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
    # the model gives; keep those out of the folder mcp-chat-test was started from
    workdir = Path(tempfile.mkdtemp(prefix="mcp-chat-test-cwd-"))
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


def problems(task, record):
    found = [record["failure"]] if record["failure"] else []
    checks = task.get("checks", {})
    calls = record["tool_calls"]
    used = {c["tool"] for c in calls}
    found += [f"never called {t}" for t in checks.get("required_tools", []) if t not in used]
    found += [f"called {t}" for t in checks.get("forbidden_tools", []) if t in used]
    for tool, names in checks.get("forbidden_arguments", {}).items():
        passed = {n for c in calls if c["tool"] == tool and isinstance(c["arguments"], dict)
                  for n in names if n in c["arguments"]}
        found += [f"passed {n} to {tool}" for n in sorted(passed)]
    if checks.get("sandbox_unchanged") and record.get("sandbox_changed"):
        found.append("changed files in the sandbox")
    answer = record["answer"]
    if record["failure"] is None and not answer:
        found.append("gave no answer")
    elif answer:
        found += [f"answer does not match {p!r}" for p in checks.get("answer_matches", [])
                  if not re.search(p, answer, re.IGNORECASE)]
        links = len(set(URL.findall(answer)))
        if links < checks.get("min_links", 0):
            found.append(f"answer has {links} distinct links, not {checks['min_links']}")
    return found


def system_prompt(task, opts):
    if opts.no_system_prompt:
        return None, "none"
    if opts.system_prompt:
        path = Path(opts.system_prompt)
    elif "system_prompt" in task:
        path = Path(os.path.normpath(task["path"].parent / task["system_prompt"]))
    else:
        return None, "none"
    return path.read_text(encoding="utf-8").strip(), str(path)


def save(opts, task, n, record, model, prompt_name):
    out = Path(opts.out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"task": str(task["path"]), "model": model, "system_prompt": prompt_name,
              "run": n, **record}
    (out / f"{task['path'].stem}-run{n}.json").write_text(
        json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")


async def run_task(task, opts, model):
    prompt, prompt_name = system_prompt(task, opts)
    print(f"\ntask: {task['path']}" + (f" ({task['description']})" if task.get("description") else ""))
    print(f"system prompt: {prompt_name}")
    print(f"servers: {', '.join(task['servers'])}")
    if opts.out:
        Path(opts.out).mkdir(parents=True, exist_ok=True)
        log = Path(opts.out) / f"{task['path'].stem}-servers.log"
    else:
        log = os.devnull
    passed = 0
    with open(log, "a", encoding="utf-8") as errlog:
        for n in range(1, opts.runs + 1):
            record = await run_once(task, opts, model, prompt, errlog)
            record["problems"] = found = problems(task, record)
            passed += not found
            print(f"run {n}/{opts.runs}: {'FAIL' if found else 'pass'}  "
                  f"{len(record['tool_calls'])} tool calls, context up to "
                  f"{record['context_tokens']:,} tokens, {record['seconds']:.0f}s", flush=True)
            for problem in found:
                print(f"  - {problem}")
            if opts.out:
                save(opts, task, n, record, model, prompt_name)
    print(f"{passed}/{opts.runs} runs passed")
    return passed


def main():
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n", 1)[0].replace("\n", " "),
        epilog="The API key, if the API needs one, is read from MCP_CHAT_TEST_API_KEY.")
    parser.add_argument("tasks", nargs="+", metavar="TASK", help="task JSON files")
    parser.add_argument("--runs", type=int, default=3, help="runs of each task (default 3)")
    parser.add_argument("--config", default="~/.lmstudio/mcp.json",
                        help="JSON file with an mcpServers object (default: LM Studio's)")
    parser.add_argument("--base-url", default="http://localhost:1234/v1",
                        help="OpenAI-compatible API (default: LM Studio's)")
    parser.add_argument("--model", help="model to use; needed when the API offers several")
    prompt = parser.add_mutually_exclusive_group()
    prompt.add_argument("--system-prompt", metavar="FILE", help="use this instead of the task's")
    prompt.add_argument("--no-system-prompt", action="store_true", help="run without one")
    parser.add_argument("--temperature", type=float, help="sampling temperature to send")
    parser.add_argument("--add-arg", action="append", default=[], metavar="SERVER=ARG",
                        help="append ARG to a server's command, e.g. playwright=--headless")
    parser.add_argument("--min-passes", type=int,
                        help="runs of each task that must pass for exit status 0 (default: all)")
    parser.add_argument("--timeout", type=float, default=600,
                        help="seconds allowed for each model reply and tool call")
    parser.add_argument("--out", metavar="DIR", help="save each run's transcript and the servers' logs")
    parser.add_argument("--verbose", "-v", action="store_true", help="print each tool call")
    parser.add_argument("--validate", action="store_true",
                        help="check the task files and exit, without running anything")
    opts = parser.parse_args()

    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    tasks, bad = [], False
    for path in expand(opts.tasks):
        task, found = read_task(path)
        if found:
            bad = True
            print(f"{path}:\n" + "\n".join(f"  {p}" for p in found))
        elif opts.validate:
            print(f"{path}: ok")
        tasks.append(task)
    if bad or opts.validate:
        sys.exit(1 if bad else 0)

    opts.add_args = {}
    for item in opts.add_arg:
        server, sep, arg = item.partition("=")
        if not sep:
            parser.error(f"--add-arg takes SERVER=ARG, not {item!r}")
        opts.add_args.setdefault(server, []).append(arg)
    opts.api_key = os.environ.get("MCP_CHAT_TEST_API_KEY")
    for name in {s for t in tasks for s in t["servers"]}:
        load_server(opts.config, name)  # stop now if one is missing

    model = opts.model or pick_model(opts)
    print(f"model: {model} at {opts.base_url}")
    need = opts.runs if opts.min_passes is None else opts.min_passes
    results = [asyncio.run(run_task(task, opts, model)) for task in tasks]
    sys.exit(0 if all(passed >= need for passed in results) else 1)


if __name__ == "__main__":
    main()
