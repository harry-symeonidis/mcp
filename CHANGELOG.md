# Changelog

All notable changes are listed here. Versions follow [Semantic Versioning](https://semver.org);
both packages (`comfyui-image-mcp` and `mcp-check`) are released together under one tag.

## [Unreleased]

### Security

- Both packages need `mcp` 1.30 or later, still below 2. With an older one, a server whose
  tool `mcp-check` calls could make it open a web address or a local file of the server's
  choice ([GHSA-rwrf-2pqf-9j8j](https://github.com/advisories/GHSA-rwrf-2pqf-9j8j)).

## [0.2.0] - 2026-12-21

### Added

- **mcp-check**, which replaces mcp-smoke-test. Without arguments it shows a menu.
  `mcp-check server` checks a server as mcp-smoke-test did, with a mark for each step.
  `mcp-check chat` gives a model a task and the MCP servers it needs through an
  OpenAI-compatible API (LM Studio's or Ollama's), several times over, and shows a grid
  of each run's checks on its tool calls, answer and files. A task can work on a copy of
  a folder that is the filesystem server's only allowed directory for the run. Six
  example tasks for markitdown (Word, Excel and PowerPoint files) and filesystem, one of
  them using both, are in `examples/chat-test/`.

### Changed

- Text files are checked out with LF line endings on every platform (`.gitattributes`), so
  a checkout shared between Windows and WSL no longer shows every file as changed.

### Removed

- **mcp-smoke-test**: use `mcp-check server`, which takes the server's name as an argument
  instead of `--server` and reads LM Studio's `mcp.json` unless `--config` says otherwise.

## [0.1.0] - 2026-10-15

First release.

### Added

- **comfyui-image-mcp**: an MCP server that generates images with a local ComfyUI.
  - Tools: `generate_image`, `list_checkpoints`, `free_image_memory`.
  - Configured through environment variables, with no hard-coded paths.
  - Starts ComfyUI on demand (loopback only, `--offline`) and leaves it running so the
    model stays loaded between sessions.
  - Returns the image to the client and reports where it was saved.
- **mcp-smoke-test**: starts any stdio MCP server from an `mcpServers` file or a command
  line, lists its tools, calls one, and saves any images it returns.
- Guides for the third-party servers (markitdown, Git, filesystem, Playwright), for
  ComfyUI with AMD ROCm on Windows, and for LM Studio and Ollama.
- Example `mcpServers` configs for Windows and Linux/macOS.

[0.2.0]: https://github.com/harry-symeonidis/mcp/releases/tag/v0.2.0
[0.1.0]: https://github.com/harry-symeonidis/mcp/releases/tag/v0.1.0
