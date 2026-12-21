<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.svg">
    <img alt="mcp: local MCP tools for LM Studio and Ollama" src="assets/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/harry-symeonidis/mcp/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/harry-symeonidis/mcp?style=flat-square&color=0284c7"></a>
  <a href="https://github.com/harry-symeonidis/mcp/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/harry-symeonidis/mcp/ci.yml?branch=main&style=flat-square&label=CI"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-4f46e5?style=flat-square"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-0284c7?style=flat-square&logo=python&logoColor=white">
  <img alt="MCP over stdio" src="https://img.shields.io/badge/MCP-stdio-0d9488?style=flat-square">
  <img alt="LM Studio: mcp.json" src="https://img.shields.io/badge/LM%20Studio-mcp.json-7c3aed?style=flat-square">
  <img alt="Ollama: via ollmcp" src="https://img.shields.io/badge/Ollama-via%20ollmcp-475569?style=flat-square">
  <img alt="Runs locally" src="https://img.shields.io/badge/runs-locally-16a34a?style=flat-square">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/third-party-servers.md">Servers</a> ·
  <a href="servers/comfyui-image">Image server</a> ·
  <a href="docs/lm-studio.md">LM Studio</a> ·
  <a href="docs/ollama.md">Ollama</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

MCP (Model Context Protocol) tools for running local language models with real
capabilities, such as reading documents, working in Git repositories, browsing and
generating images, from [LM Studio](https://lmstudio.ai) or an
[Ollama](https://ollama.com) MCP client. Everything runs on the local machine; nothing
here needs an account or a cloud API.

## How it fits together

```mermaid
flowchart LR
    subgraph clients["Chat client"]
        lms["LM Studio"]
        oll["ollmcp + Ollama"]
    end
    subgraph servers["MCP servers (stdio)"]
        fs["📁 filesystem"]
        md["📄 markitdown"]
        git["🌿 git"]
        pw["🌐 playwright"]
        img["🎨 comfyui-image-mcp"]
    end
    clients --> servers
    fs --> files[("Local files")]
    md --> files
    git --> repos[("Git repositories")]
    pw --> browser["Browser"]
    img --> comfy["ComfyUI on 127.0.0.1"] --> gpu["Local GPU"]

    classDef client fill:#4f46e5,stroke:#312e81,color:#fff
    classDef server fill:#0d9488,stroke:#115e59,color:#fff
    classDef local fill:#e0f2fe,stroke:#0284c7,color:#0f172a
    class lms,oll client
    class fs,md,git,pw,img server
    class files,repos,browser,comfy,gpu local
    style clients fill:#4f46e51a,stroke:#4f46e5
    style servers fill:#0d94881a,stroke:#0d9488
```

## What's here

| Path | What it is |
|---|---|
| [`servers/comfyui-image/`](servers/comfyui-image) | **comfyui-image-mcp**, an MCP server that generates images with a local ComfyUI (`generate_image`, `list_checkpoints`, `free_image_memory`) |
| [`tools/`](tools) | **mcp-check**, which checks that a stdio MCP server starts and its tools answer, and gives a local model the same task several times over to show which checks each run passes |
| [`examples/`](examples) | `mcpServers` configs for Windows and Linux/macOS with every server below, and example tasks for `mcp-check chat` |
| [`docs/third-party-servers.md`](docs/third-party-servers.md) | Install and usage notes for the third-party servers |
| [`docs/lm-studio.md`](docs/lm-studio.md) | Using the servers from LM Studio |
| [`docs/ollama.md`](docs/ollama.md) | Using the servers with Ollama through an MCP client |

## The server set

| | Server | Gives the model | Source |
|---|---|---|---|
| 📁 | filesystem | Read/write/search files in chosen folders | npm `@modelcontextprotocol/server-filesystem` |
| 📄 | markitdown | PDF, DOCX, PPTX, XLSX, HTML → Markdown | PyPI `markitdown-mcp` |
| 🌿 | git | Status, diff, log, stage, commit, branch (no push) | PyPI `mcp-server-git` |
| 🌐 | playwright | A real browser | npm `@playwright/mcp` |
| 🎨 | image | Local text-to-image | this repo, plus ComfyUI and a checkpoint |

Only `comfyui-image-mcp` and `mcp-check` live in this repository. The others are
installed from their package registries. ComfyUI, PyTorch and model weights are large
downloads and are documented, not committed.

## Quick start

1. **Pick a folder for the servers**, e.g. `C:\mcp` or `/opt/mcp`. The examples use those.
2. **Install the third-party servers** you want, as described in
   [docs/third-party-servers.md](docs/third-party-servers.md). Each Python server gets
   its own virtual environment.
3. **Install this repo's packages** (see [Install](#install)). `mcp-check` is useful for
   everyone. `comfyui-image-mcp` is only needed for image generation, after setting
   up ComfyUI and a checkpoint ([servers/comfyui-image/README.md](servers/comfyui-image/README.md)).
4. **Configure the client.** Copy the matching file from [`examples/`](examples), fix
   the paths, and remove servers you didn't install:
   - LM Studio: merge it into `~/.lmstudio/mcp.json` ([docs/lm-studio.md](docs/lm-studio.md)).
   - Ollama: `ollmcp --servers-json <file>` ([docs/ollama.md](docs/ollama.md)).
5. **Check each server** before using it in a chat:
   ```sh
   mcp-check server markitdown --config <file>
   ```
6. **Give the chat a system prompt** for the servers it uses. Without one, a model can
   keep calling tools and never answer. [`mcp-check chat`](#mcp-check) shows whether a
   prompt helps.

## Install

Every [release](https://github.com/harry-symeonidis/mcp/releases) has a wheel and a
source archive for each package, plus `SHA256SUMS`. Copy the exact commands from the
release notes, or put the version you want in place of `<version>` below. Release 0.1.0
has the earlier `mcp-smoke-test` in place of `mcp-check`.

**As commands on your PATH**, each in its own isolated environment, with
[uv](https://docs.astral.sh/uv/) (or `pipx install` with the same URLs):

```sh
uv tool install https://github.com/harry-symeonidis/mcp/releases/download/v<version>/mcp_check-<version>-py3-none-any.whl
uv tool install https://github.com/harry-symeonidis/mcp/releases/download/v<version>/comfyui_image_mcp-<version>-py3-none-any.whl
```

**Into a virtual environment** with pip:

```sh
python -m venv .venv
.venv/bin/pip install https://github.com/harry-symeonidis/mcp/releases/download/v<version>/comfyui_image_mcp-<version>-py3-none-any.whl
```

**From a checkout**, without packaging:

```sh
git clone https://github.com/harry-symeonidis/mcp.git && cd mcp
pip install -r requirements.txt
python tools/mcp_check.py
```

The installed commands are `comfyui-image-mcp` (point your client's `command` at it) and
`mcp-check`. `uv tool dir --bin` shows where uv puts them.

## mcp-check

Finds out whether a problem in a chat is the server, the model or the prompt.
It checks that an MCP server starts and its tools answer, then gives a local model
the same task several times and shows which checks each run passed.

Run `mcp-check` with no arguments for a menu, or give a command:

```sh
# start a server from LM Studio's mcp.json, list its tools and call one
mcp-check server markitdown --call convert_to_markdown --args '{"uri": "file:///tmp/report.docx"}'

# give a model every example task five times
mcp-check chat examples/chat-test/*.json --runs 5 --model qwen3.6-35b-a3b
```

A model test ends with a grid, a row per check and a column per run:

```text
documents · every action item in a Word document, with its owner and due date
  servers: markitdown · system prompt: none
  Run 1 of 3  ✓ passed · 1 tool call · 664 tokens · 26 s
  Run 2 of 3  ✓ passed · 1 tool call · 662 tokens · 34 s
  Run 3 of 3  ✓ passed · 1 tool call · 660 tokens · 26 s

  ┌─────────────────────────────┬───┬───┬───┬────────┐
  │ Check                       │ 1 │ 2 │ 3 │ Passed │
  ├─────────────────────────────┼───┼───┼───┼────────┤
  │ Gave an answer              │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Used at most 3 tool calls   │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Called convert_to_markdown  │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions Priya Shah  │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions 14 November │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions Tom Becker  │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions 21 November │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions Lena Novak  │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions 28 November │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions Alex Moreno │ ✓ │ ✓ │ ✓ │  3/3   │
  │ Answer mentions 17 November │ ✓ │ ✓ │ ✓ │  3/3   │
  ├─────────────────────────────┼───┼───┼───┼────────┤
  │ Run passed                  │ ✓ │ ✓ │ ✓ │  3/3   │
  └─────────────────────────────┴───┴───┴───┴────────┘

  ✓ 3 of 3 runs passed · median 1 tool call · up to 664 tokens · median 26.1 s a run
```

Servers, tasks and checks are described in [tools/README.md](tools/README.md).

## Keeping it local

- `comfyui-image-mcp` talks only to ComfyUI on loopback. When it starts ComfyUI, it binds
  ComfyUI to `127.0.0.1` with `--offline`.
- markitdown and git read and change only local files. markitdown will fetch `http(s)`
  URLs if the model asks it to.
- Playwright browses the internet by design. Leave it disabled in chats that should stay
  offline.
- `mcp-check chat` sends the task's messages and the tools' results only to the chat API
  given by `--base-url`, LM Studio on `localhost` by default.
- `npx -y` contacts the npm registry each time a server starts. Install pinned versions
  locally for a fully offline setup
  ([how](docs/third-party-servers.md#pinning-versions-and-offline-use)).

## Removing everything

1. Delete the server entries from the client config (`mcp.json` / the ollmcp servers file).
2. Stop ComfyUI if it is running (see the image server README).
3. Delete the servers folder (each server is a self-contained virtual environment or
   npm folder), plus the ComfyUI checkout, its environment and any models.
4. Optional: `pip cache purge` and `npm cache clean --force` to drop downloaded packages
   (the ROCm PyTorch wheels alone are several GB).

## Contributing

Questions go in [Discussions](../../discussions), and bugs and requests in
[Issues](../../issues). Pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).
Report security problems privately ([SECURITY.md](SECURITY.md)). Everyone taking part
is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE). Use, fork, modify and redistribute freely. The third-party servers,
ComfyUI, PyTorch and model weights have their own licences.
