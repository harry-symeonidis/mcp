# Using these servers with LM Studio

LM Studio runs MCP servers itself. Each server listed in its `mcp.json` becomes an
integration (`mcp/<name>`) that you turn on per chat.

## Where the config lives

| OS | Path |
|---|---|
| Windows | `%USERPROFILE%\.lmstudio\mcp.json` |
| macOS / Linux | `~/.lmstudio/mcp.json` |

The file uses the common `mcpServers` format (see [`examples/`](../examples)). LM Studio
picks up changes when the file is saved and creates a plugin folder per server under
`.lmstudio/extensions/plugins/mcp/`. Back the file up before editing it by hand.

## Using a server in a chat

1. Load a model trained for tool use.
2. Turn the integration on for the chat (`mcp/markitdown`, `mcp/git`, `mcp/image`, ...).
3. Give the chat a system prompt for the servers you turned on. Without one, a model can
   browse for 30 steps without answering. [`mcp-chat-test`](#testing-a-model-and-a-prompt-outside-lm-studio)
   shows whether a prompt helps.
4. Ask for the task in plain words. Naming the tool and giving full paths helps smaller
   models, e.g. *"Use convert_to_markdown on file:///C:/docs/report.pdf and summarise it."*

## Things that trip people up

- **Context length.** Tool results go into the context. A browser snapshot or a long
  document can exceed a small context window; the server log then shows
  `request (N tokens) exceeds the available context size`. Load the model with a larger
  context, or ask for smaller pieces. Flint (`recursivesi/flint`, 40B), for example, loads
  with 8,192 tokens: Playwright's 25 tool definitions take about 4,000 of them, and one
  news page's snapshot overflows the rest. At 65,536 tokens it needed about 2.9 GiB more
  memory (26.5 GiB instead of 23.6). Set the context length per model in My Models; `lms
  load --context-length` sets it for that load only.
- **API server authentication.** When **Require Authentication** is on (Developer page →
  Server Settings; off by default), the local API at `http://localhost:1234` answers any
  request without a valid token with HTTP 401 and `"code": "invalid_api_key"`. To get a
  token, click **Manage Tokens** under that switch, then **Create new token**. LM Studio
  shows the token only once. A token without extra permissions has general access to the
  API, which includes `/v1/models` and `/v1/chat/completions`. Send it as
  `Authorization: Bearer <token>`; `mcp-chat-test` reads it from `MCP_CHAT_TEST_API_KEY`.
  You can turn the switch off instead, but then `/api/v1/chat` cannot use `mcp.json`
  servers (see [below](#testing-a-model-and-a-prompt-outside-lm-studio)). Names are as of
  LM Studio 0.4.31.
- **Images from tools.** Image results (for example from `comfyui-image-mcp`) are stored
  in the conversation's working folder under `.lmstudio/`. Whether they display inline and
  reach the model depends on the LM Studio version, so the image server also returns the
  file path.
- **Server logs.** Each MCP server's stderr goes to LM Studio's server log
  (`.lmstudio/server-logs/<yyyy-mm>/`), tagged `Plugin(mcp/<name>)`. Lines tagged `[ERROR]`
  there are often just stderr output, not failures.
- **Child processes.** LM Studio is a Node/Electron app, so a server's detached child
  processes (such as ComfyUI started by `comfyui-image-mcp`) keep running after LM Studio
  stops the server.

## Checking a server outside LM Studio

Use [`tools/mcp_smoke_test.py`](../tools/mcp_smoke_test.py) with the same `mcp.json`:

```sh
python tools/mcp_smoke_test.py --config ~/.lmstudio/mcp.json --server markitdown \
  --call convert_to_markdown --args '{"uri": "file:///C:/docs/report.pdf"}'
```

## Testing a model and a prompt outside LM Studio

[`mcp-chat-test`](../tools/README.md#mcp-chat-test) gives a loaded model a task with the
servers in the same `mcp.json`, several times over, and checks each run. It needs the API
server running (Developer tab, or `lms server start`):

```sh
mcp-chat-test examples/chat-test/documents.json --runs 5 --model recursivesi/flint \
  --system-prompt my-prompt.md
```

It talks to the OpenAI-compatible `/v1/chat/completions` and runs the servers itself.
LM Studio's own `/api/v1/chat` can use `mcp.json` integrations too, but in 0.4.28 it
answered 403 unless "Require Authentication" and "Allow calling servers from mcp.json"
were both on in the server settings.
