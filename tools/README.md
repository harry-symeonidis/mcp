# mcp-check

Finds out whether a problem in a chat is the server, the model or the prompt.
It checks that an MCP server starts and its tools answer, then gives a local model
the same task several times and shows which checks each run passed.

```text
mcp-check                    a menu, in a terminal
mcp-check server [NAME] [--config FILE] [--call TOOL] [--args JSON] [--save-dir DIR]
                 [--timeout SECONDS] [--max-chars N] [-- COMMAND ARGS...]
mcp-check chat TASK... [--runs N] [--model ID] [--base-url URL] [--config FILE]
               [--system-prompt FILE | --no-system-prompt] [--temperature T]
               [--add-arg SERVER=ARG] [--min-passes N] [--timeout SECONDS]
               [--out DIR] [--verbose]
mcp-check validate TASK...
```

Servers come from an `mcpServers` JSON file (the format LM Studio's `mcp.json` and
ollmcp's `--servers-json` use), LM Studio's `~/.lmstudio/mcp.json` by default. Models are
reached through an OpenAI-compatible chat API, LM Studio's `http://localhost:1234/v1` by
default. On Windows, `npx`-style commands are resolved to their `.cmd` shims automatically.

Without installing, run it as a script: `python tools/mcp_check.py ...` (it needs
`pip install "mcp>=1.30,<2"`). Marks and colours need a terminal; in a file or a pipe the
output is plain text, and `NO_COLOR` turns colours off.

## The menu

Run `mcp-check` with no arguments. It lists the servers in your `mcp.json`, the tasks in
`examples/chat-test/` and the models the API offers, and asks for a tool's arguments one
by one:

```text
mcp-check
Finds out whether a problem in a chat is the server, the model or the prompt.
It checks that an MCP server starts and its tools answer, then gives a local model
the same task several times and shows which checks each run passed.

  1  Check a server    start it, list its tools, call one
  2  Test a model      run tasks several times, check each run
  3  Check task files  validate tasks without a model
  q  Quit

Choose:
```

## Checking a server

`mcp-check server` starts a server, lists its tools and, with `--call`, calls one. Text
results are cut to `--max-chars`; images are saved to `--save-dir`. The exit status is 0
when every step passed, so a tool that returns an error fails the check.

```text
$ mcp-check server markitdown --call convert_to_markdown --args '{"uri": "file:///C:/docs/minutes.docx"}'

Server check · markitdown

  ✓ Started                  markitdown · 2.3 s
  ✓ Listed its tools         1 tool
      convert_to_markdown  Convert a resource described by an http:, https:, file: or data: U…
  ✓ Called the tool          convert_to_markdown · 0.1 s
      **Network refresh: project meeting**

      Tuesday 3 November 2026, 10:00 to 11:00, online
      …
```

When a server does not start, the check shows why and the last lines the server wrote.

```sh
# a server from LM Studio's mcp.json
mcp-check server markitdown

# another config, and a tool call with arguments
mcp-check server git --config mcp.json --call git_status --args '{"repo_path": "/path/to/repo"}'

# a server straight from the command line, saving the image it returns
mcp-check server --save-dir out --call generate_image \
  --args '{"prompt": "a lighthouse at dusk"}' -- comfyui-image-mcp
```

## Testing a model

`mcp-check chat` gives a model each task several times. For each run it starts the
task's servers, sends the task's message to the model with the servers' tools, makes the
tool calls the model asks for, and stops when the model answers. Then it checks the run
against the task and draws a grid: a row per check, a column per run.

```text
$ mcp-check chat examples/chat-test/find-and-read.json --runs 3 --model qwen/qwen4-35b-a3b

Model test · qwen/qwen4-35b-a3b at http://localhost:1234/v1

find-and-read · a Word document found among other files and read, without changing a file
  servers: filesystem, markitdown · system prompt: none
  Run 1 of 3  ✓ passed · 3 tool calls · 2,485 tokens · 31 s
  Run 2 of 3  ✓ passed · 3 tool calls · 2,511 tokens · 28 s
  Run 3 of 3  ✓ passed · 6 tool calls · 2,560 tokens · 35 s

  ┌───────────────────────────────────┬───┬───┬───┬────────┐
  │ Check                             │ 1 │ 2 │ 3 │ Passed │
  ├───────────────────────────────────┼───┼───┼───┼────────┤
  │ Gave an answer                    │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Used at most 10 tool calls        │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Called convert_to_markdown        │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Did not call write_file           │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Did not call edit_file            │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Did not call create_directory     │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Did not call move_file            │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Changed no files                  │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions the supplier risk │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions the hiring risk   │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions the currency risk │ ✓ │ ✓ │ ✓ │  3/3   │
  ├───────────────────────────────────┼───┼───┼───┼────────┤
  │ Run passed                        │ ✓ │ ✓ │ ✓ │  3/3   │
  └───────────────────────────────────┴───┴───┴───┴────────┘

  ✓ 3 of 3 runs passed · median 3 tool calls · up to 2,560 tokens · median 30.7 s a run
```

The exit status is 0 when at least `--min-passes` runs of each task passed (all of them by
default). The servers start in a new, empty folder that is deleted after the run, so files
a server saves where it runs, such as a Playwright snapshot the model gave a file name,
don't end up in your folder.

`--model` is needed when the API offers more than one chat model; LM Studio's embedding
models are left out.

```sh
# five runs of every example task
mcp-check chat examples/chat-test/*.json --runs 5 --model recursivesi/flint

# one task with a system prompt of your own, saving each run's transcript
mcp-check chat examples/chat-test/files.json --system-prompt my-prompt.md --out results

# a task of your own that browses, with the browser out of sight
mcp-check chat my-task.json --add-arg playwright=--headless

# Ollama instead of LM Studio
mcp-check chat task.json --base-url http://localhost:11434/v1 --model qwen3:14b

# check task files without running anything
mcp-check validate examples/chat-test/*.json
```

### Tasks

A task is a JSON file. This is [`examples/chat-test/files.json`](../examples/chat-test/files.json):

```json
{
  "description": "every TODO note in a small project, found without changing a file",
  "servers": ["filesystem"],
  "sandbox": "fixtures/project",
  "message": "Find every TODO note in the project at {sandbox} and tell me which file each one is in.",
  "max_tool_calls": 12,
  "checks": {
    "forbidden_tools": ["write_file", "edit_file", "create_directory", "move_file"],
    "sandbox_unchanged": true,
    "answer_matches": [
      "retry", "app\\.py",
      "port", "settings\\.py",
      {"pattern": "restor", "label": "restoring"}, "notes\\.md"
    ]
  }
}
```

| Key | What it is |
|---|---|
| `message` | What the user says. Required |
| `servers` | Server names in the `--config` file. Required. No two may offer a tool of the same name |
| `system_prompt` | A file, relative to the task file. `--system-prompt` and `--no-system-prompt` override it |
| `sandbox` | A folder, relative to the task file, copied to a new temporary folder for each run and deleted after it. In the message, `{sandbox}` becomes the copy's path and `{sandbox:minutes.docx}` a file in it. The copy is the run's only MCP root, so servers that honour roots, such as the filesystem server, can reach nothing else |
| `max_tool_calls` | The run stops, and fails, when the model asks for more (default 20) |
| `description` | Shown with the results |

Every run is checked for an answer and for staying within `max_tool_calls`. The other
checks are optional:

| Check | Row in the grid | Fails when |
|---|---|---|
| `required_tools` | Called *tool* | the tool was never called |
| `forbidden_tools` | Did not call *tool* | the tool was called, whether or not the call succeeded |
| `forbidden_arguments` | Did not pass *argument* to *tool* | the argument was passed, e.g. `{"browser_snapshot": ["filename"]}` |
| `answer_matches` | Answer mentions *pattern* | the answer does not match the regular expression (case is ignored). Give `{"pattern": ..., "label": ...}` to show a label instead of the pattern |
| `min_links` | Answer has *n* or more links | the answer has fewer distinct `http(s)` links |
| `sandbox_unchanged` | Changed no files | a file or folder in the sandbox was added, changed or removed |

A run also fails when the API answers with an error, such as a context overflow, or when a
tool call takes longer than `--timeout`; the reason is shown under the grid. A run that
gives no answer shows a dash for the checks on the answer. An unknown key or check is an
error, so a misspelt check cannot pass unnoticed.

### Example tasks

The tasks in [`examples/chat-test/`](../examples/chat-test) work on small fixtures beside
them and need no system prompt. With LM Studio 0.4.32, Qwen4-35B-A3B, Qwen3.6-35B-A3B and
Flint (40B) each passed every one of them in five runs out of five, except Flint on `files`
(four).

| Task | Servers | The model has to |
|---|---|---|
| `documents` | markitdown | list the action items, owners and dates in a Word document |
| `spreadsheet` | markitdown | find which region missed its September target, and by how much, in a workbook with two months |
| `slides` | markitdown | take two facts from different slides of a presentation |
| `files` | filesystem | find every TODO note in a small project, without changing a file |
| `code-question` | filesystem | trace which server and port the project uploads to, and where they are set |
| `find-and-read` | filesystem, markitdown | find a Word document among other files, convert it and list its risks |

### Notes

- **Why it runs the servers itself.** LM Studio's own chat API, `/api/v1/chat`, can use
  the integrations in `mcp.json`, but in LM Studio 0.4.28 it refused them with 403 unless
  "Require Authentication" and "Allow calling servers from mcp.json" were both on in the
  server settings. `mcp-check` uses the OpenAI-compatible `/v1/chat/completions` instead,
  offers the tools as functions, and makes the calls itself.
- **The model's settings stay LM Studio's.** Context length and the rest come from how
  the model is loaded. Each run's line gives the largest prompt the API reported; compare
  it with the context length the model was loaded with.
- **Results vary from run to run**, which is why a task runs several times.
- **`--out DIR`** saves each run as JSON (messages, tool calls, answer and each check) and
  appends the servers' stderr to a log beside them. Without it, server output is discarded.
- **Images** a tool returns reach the model as a placeholder: tool messages in the chat
  API carry text only.
- **An API key**, when the API needs one, is read from `MCP_CHECK_API_KEY`.
- Tested with LM Studio 0.4.31 and 0.4.32 on Windows 11. Ollama's OpenAI-compatible API
  should work the same way, but has not been tried.
