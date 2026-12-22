# SonarQube MCP (optional)

Sonar's official server, `sonarsource/sonarqube-mcp` ([README](https://github.com/SonarSource/sonarqube-mcp-server)), lets the review read the user's own SonarQube. It needs Docker (or Podman): if neither is there, say so and stop; install nothing.

Offer once: "Do you use SonarQube? I can add its MCP server, read-only." On no, skip. If a `sonarqube` server is already configured, leave it and report it.

Ask the user for the server URL and to paste a user token (SonarQube Cloud: also the organization key, as `SONARQUBE_ORG`). Never look for a token in credential files, environment dumps or other tools' configs. Use global (user-level) config only: a token never goes in a project file. Show the change with the token masked, say it will be stored as plain text in that file, and ask before writing.

Environment, always with read-only on:

```
SONARQUBE_URL=<url>
SONARQUBE_TOKEN=<pasted token>
SONARQUBE_READ_ONLY=true
```

Command: `docker run --init -i --rm -e SONARQUBE_URL -e SONARQUBE_TOKEN -e SONARQUBE_READ_ONLY sonarsource/sonarqube-mcp` (add `-e SONARQUBE_ORG` for Cloud).

| Tool | Where | Shape |
|---|---|---|
| Claude Code | `claude mcp add --scope user sonarqube --env NAME=value ... -- docker run ...` (don't open `~/.claude.json`; check with `claude mcp list`) | CLI |
| OpenCode | global `opencode.json(c)` | `mcp.servers.sonarqube` (V1 configs: `mcp.sonarqube`; follow the file): `"type": "local"`, `"command": [...]`, `"environment": {...}` |
| Cursor | `~/.cursor/mcp.json` | `mcpServers.sonarqube`: `command`, `args`, `env` |
| Copilot CLI | `~/.copilot/mcp-config.json` | `mcpServers.sonarqube`: `"type": "local"`, `command`, `args`, `env`, `"tools": ["*"]` |
| VS Code | user `mcp.json` | `servers.sonarqube`: `"type": "stdio"`, `command`, `args`, `env` |

Undo: remove the `sonarqube` entry (Claude Code: `claude mcp remove --scope user sonarqube`).
