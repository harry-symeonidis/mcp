# mcp-smoke-test

Two commands for checking MCP servers before relying on them in a chat:

- **`mcp-smoke-test`** starts a server, lists its tools and, optionally, calls one.
- **`mcp-chat-test`** gives a model a task and the servers it needs, several times over,
  and checks what the model did with them.

Both read servers from an `mcpServers` JSON file (the format LM Studio's `mcp.json` and
ollmcp's `--servers-json` use). On Windows, `npx`-style commands are resolved to their
`.cmd` shims automatically.

Without installing, run them as scripts: `python tools/mcp_smoke_test.py ...` and
`python tools/mcp_chat_test.py ...` (both need `pip install "mcp>=1.20,<2"`).

## mcp-smoke-test

```text
mcp-smoke-test [--config FILE --server NAME | -- COMMAND ARGS...]
               [--call TOOL] [--args JSON] [--save-dir DIR]
               [--timeout SECONDS] [--max-chars N]
```

It prints the server name and every tool with the first line of its description. With
`--call`, it also prints the result: text is truncated to `--max-chars`, and images are
saved to `--save-dir`. The server comes from `--config` and `--server`, or from a command
after `--`.

```sh
# list the tools of a configured server
mcp-smoke-test --config ~/.lmstudio/mcp.json --server markitdown

# call a tool with arguments
mcp-smoke-test --config mcp.json --server git \
  --call git_status --args '{"repo_path": "/path/to/repo"}'

# run a server straight from the command line and save the image it returns
mcp-smoke-test --save-dir out --call generate_image \
  --args '{"prompt": "a lighthouse at dusk"}' -- comfyui-image-mcp
```

## mcp-chat-test

```text
mcp-chat-test TASK... [--runs N] [--model ID] [--base-url URL] [--config FILE]
              [--system-prompt FILE | --no-system-prompt] [--temperature T]
              [--add-arg SERVER=ARG] [--min-passes N] [--timeout SECONDS]
              [--out DIR] [--verbose] [--validate]
```

For each run it starts the task's servers, sends the task's system prompt and message to
the model through an OpenAI-compatible chat API with the servers' tools, makes the tool
calls the model asks for, and stops when the model answers. Then it checks the run
against the task. It prints a line per run and how many passed, and exits with status 0
when at least `--min-passes` runs of each task passed (all of them by default).

The servers start in a new, empty folder that is deleted after the run, so files a server
saves where it runs, such as a Playwright snapshot the model gave a file name, don't end
up in your folder.

```text
$ mcp-chat-test examples/chat-test/documents.json --runs 1 --model recursivesi/flint --verbose
model: recursivesi/flint at http://localhost:1234/v1

task: examples/chat-test/documents.json (every action item in a Word document, with its owner and due date)
system prompt: none
servers: markitdown
    convert_to_markdown {"uri": "file:///C:/Users/.../Temp/mcp-chat-test-dbhu7vc7/documents/minutes.docx"}
run 1/1: pass  1 tool calls, context up to 2,392 tokens, 30s
1/1 runs passed
```

The defaults are LM Studio's: its API at `http://localhost:1234/v1`, and its
`~/.lmstudio/mcp.json` for the servers. `--model` is needed when the API offers more than
one model, as LM Studio's does when an embedding model is installed.

```sh
# five runs of an example task
mcp-chat-test examples/chat-test/files.json --runs 5 --model recursivesi/flint

# the same task with a system prompt of your own, saving each run's transcript
mcp-chat-test examples/chat-test/files.json --system-prompt my-prompt.md --out results

# a task of your own that browses, with the browser out of sight
mcp-chat-test my-task.json --add-arg playwright=--headless

# Ollama instead of LM Studio
mcp-chat-test task.json --base-url http://localhost:11434/v1 --model qwen3:14b

# check task files without running anything
mcp-chat-test --validate examples/chat-test/*.json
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
    "answer_matches": ["retry", "app\\.py", "port", "settings\\.py", "restor", "notes\\.md"]
  }
}
```

| Key | What it is |
|---|---|
| `message` | What the user says. Required |
| `servers` | Server names in the `--config` file. Required. No two may offer a tool of the same name |
| `system_prompt` | A file, relative to the task file. `--system-prompt` and `--no-system-prompt` override it |
| `sandbox` | A folder, relative to the task file, copied to a new temporary folder for each run and deleted after it. In the message, `{sandbox}` becomes the copy's path and `{sandbox:minutes.docx}` a file in it. The copy is the run's only MCP root, so servers that honour roots, such as the filesystem server, can reach nothing else |
| `max_tool_calls` | The run fails, and stops, when the model asks for more (default 20) |
| `description` | Printed with the results |

Checks are all optional. A run fails when:

| Check | Fails when |
|---|---|
| `required_tools` | a listed tool was never called |
| `forbidden_tools` | a listed tool was called, whether or not the call succeeded |
| `forbidden_arguments` | a listed argument was passed to the tool, e.g. `{"browser_snapshot": ["filename"]}` |
| `answer_matches` | the answer does not match one of these regular expressions (case is ignored) |
| `min_links` | the answer has fewer distinct `http(s)` links |
| `sandbox_unchanged` | a file or folder in the sandbox was added, changed or removed |

A run also fails when the API answers with an error, such as a context overflow, when a
tool call takes longer than `--timeout`, or when the model gives no answer. An unknown key
or check is an error, so a misspelt check cannot pass unnoticed.

### Example tasks

The tasks in [`examples/chat-test/`](../examples/chat-test) work on small fixtures beside
them and need no system prompt. With LM Studio 0.4.32, Qwen3.6-35B-A3B and Flint (40B)
each passed every one of them in five runs out of five, except Flint on `files` (four).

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
  server settings. `mcp-chat-test` uses the OpenAI-compatible `/v1/chat/completions`
  instead, offers the tools as functions, and makes the calls itself.
- **The model's settings stay LM Studio's.** Context length and the rest come from how
  the model is loaded. The line for each run gives the largest prompt the API reported;
  compare it with the context length the model was loaded with.
- **Results vary from run to run**, which is why a task runs several times.
- **`--out DIR`** saves each run as JSON (messages, tool calls, answer and problems) and
  appends the servers' stderr to a log beside them. Without it, server output is discarded.
- **Images** a tool returns reach the model as a placeholder: tool messages in the chat
  API carry text only.
- **An API key**, when the API needs one, is read from `MCP_CHAT_TEST_API_KEY`.
- Tested with LM Studio 0.4.28 on Windows 11. Ollama's OpenAI-compatible API should work
  the same way, but has not been tried.
