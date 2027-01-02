# Memtrace Rail for Hermes Agent

[![Latest release](https://img.shields.io/github/v/release/clsferguson/hermes-memtrace-rail)](https://github.com/clsferguson/hermes-memtrace-rail/releases/latest)

Bring [Memtrace Rail](https://www.memtrace.io/docs/cli/rail) to [Hermes Agent](https://hermesagent.com/docs).

Memtrace gives coding agents a way to find source code using an indexed knowledge graph. Hermes can already use Memtrace through its MCP tools and skills.

## Why this exists

Hermes already provides a [`pre_tool_call` hook](https://hermesagent.com/docs/user-guide/features/hooks), but [Memtrace does not yet automatically register a Rail adapter for Hermes](https://www.memtrace.io/docs/cli/rail). This plugin connects the two using their existing interfaces, without requiring a patch to Hermes itself.

The goal is to bridge that gap, not maintain a second implementation of Rail. Once Memtrace offers an official Hermes integration with equivalent discovery routing, result delivery and fallback behavior, this plugin can be retired.

## How it works

When Hermes tries to run a discovery command such as `rg`, `grep` or `find`, the plugin asks Memtrace whether it has a useful result for that search.

- **Relevant result:** In Rail or Strict mode, Hermes receives Memtrace's context instead of running the original search.
- **No relevant result:** The original command runs normally.
- **Memtrace unavailable:** The original command runs normally.

This is an opt-in way to get more value from Memtrace during an ordinary coding session, without requiring the model to remember to call a particular MCP tool. It complements your existing Memtrace skills and MCP configuration.

## Quick start

You'll need:

- Hermes Agent with plugin support.
- Memtrace installed and running with your repository indexed.
- A local Hermes terminal backend for automatic routing.

Install the plugin using Hermes's built-in plugin manager:

```bash
hermes plugins install https://github.com/clsferguson/hermes-memtrace-rail
hermes plugins enable memtrace-rail
```

If you use separate Hermes profiles, install and enable the plugin for each profile you want to use it with, for example:

```bash
hermes -p developer plugins install https://github.com/clsferguson/hermes-memtrace-rail
hermes -p developer plugins enable memtrace-rail
```

Set your desired Rail mode in the environment used by Hermes (for example, `~/.hermes/.env` or the named profile's own `.env` file):

```dotenv
MEMTRACE_RAIL=rail
```

If you've already configured Memtrace's Rail mode, you can leave that setting in place. Reload or restart the agent if your Hermes version requires it.

From an indexed repository, ask Hermes to locate a function or class. When Memtrace supplies a matching result, look for a tool response beginning with **Memtrace Rail:**. If the search falls back to the regular tool, that may be normal.

## Install with your Hermes agent

Prefer to let Hermes handle the installation? Copy this prompt into your Hermes chat:

```text
Install and enable Memtrace Rail for my current Hermes profile:
https://github.com/clsferguson/hermes-memtrace-rail

Use Hermes's native plugin manager. If the plugin is already installed,
update it instead. Verify the installed version and that it is enabled.
Check whether the Memtrace CLI and the existing indexed workspace owner
are available, and report the current Rail mode. If it is not rail or
strict, explain the per-profile setting and ask before changing it.

Preserve my existing Memtrace configuration and other profiles. Respect
normal installation and security approval prompts. Do not force an update,
reindex my workspace, or restart the gateway without asking. Report the
installation result and any remaining setup steps.
```

## Optional: native file search

Hermes also has a built-in `search_files` tool. To include supported content searches in Rail routing, set:

```dotenv
MEMTRACE_RAIL_NATIVE_SEARCH=1
```

This is off by default. It only routes searches when the plugin can establish the actual local workspace Hermes is using.

## Configuration

| Setting | Purpose | Default |
| --- | --- | --- |
| `MEMTRACE_RAIL` | Memtrace's mode: `off`, `observe`, `nudge`, `rail`, or `strict` | Existing Memtrace configuration |
| `MEMTRACE_RAIL_NATIVE_SEARCH` | Include eligible native content searches | Off |
| `MEMTRACE_RAIL_BIN` | Path to the Memtrace CLI | `memtrace` on PATH |
| `MEMTRACE_RAIL_HOOK_TIMEOUT_S` | Router subprocess timeout in seconds | 5 |
| `MEMTRACE_RAIL_REPO_ID` | Explicit repository ID if automatic resolution is ambiguous | Automatic |

Other Memtrace Rail settings are passed through unchanged. See [Memtrace's Rail documentation](https://www.memtrace.io/docs/cli/rail) for its modes and options.

## Update or disable

```bash
hermes plugins update memtrace-rail
```

To switch the plugin off without uninstalling Memtrace:

```bash
hermes plugins disable memtrace-rail
```

Use `hermes -p <profile>` for a particular profile. Hermes's normal Git-based plugin update mechanism tracks the default branch, not development prerelease tags.

## Limitations

- The adapter substitutes relevant results in Rail and Strict modes. Nudge-mode enrichment alongside a raw search is not implemented.
- Compound commands, potentially modifying commands, remote or unproven workspaces, and unsupported searches pass through.
- Direct file reads and native filename/count-only searches are not replaced. Memtrace MCP tools remain available for explicit lookups.
- The plugin is designed to **fail open** on misses, router errors and outages. Hermes's own hook timeout and permissions still apply; this is not a security policy engine.

Tested with Memtrace 1.2.24 and Hermes Agent's pre-tool-call plugin and shell-hook interfaces. The latest release is validated against its exact source in CI.

See [advanced configuration, compatibility and shell-hook installation](docs/advanced.md) for more detail.

## Development

- [Changelog](CHANGELOG.md)
- [Releases](https://github.com/clsferguson/hermes-memtrace-rail/releases)
- [Stable and development release channels](docs/release-channels.md)

Feedback and bug reports are welcome in [GitHub Issues](https://github.com/clsferguson/hermes-memtrace-rail/issues).

## License

[MIT](LICENSE). This is an independent community adapter, not an official Memtrace integration. It uses Memtrace's public CLI and does not bundle or modify Memtrace itself.
