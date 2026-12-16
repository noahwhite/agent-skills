---
description: Refinement product owner with shell, file and skill tools and no MCP tool
mode: all
permissions:
  - { action: "*", resource: "*", effect: deny }
  - { action: "shell", resource: "*", effect: allow }
  - { action: "read", resource: "*", effect: allow }
  - { action: "read", resource: "*.env", effect: deny }
  - { action: "read", resource: "*.env.*", effect: deny }
  - { action: "read", resource: "*.env.example", effect: allow }
  - { action: "edit", resource: "*", effect: allow }
  - { action: "glob", resource: "*", effect: allow }
  - { action: "grep", resource: "*", effect: allow }
  - { action: "skill", resource: "*", effect: allow }
  - { action: "external_directory", resource: "/tmp/agent-skills/*", effect: allow }
  - { action: "external_directory", resource: "~/.agents/skills/*", effect: allow }
  - { action: "external_directory", resource: "~/.claude/skills/*", effect: allow }
  - { action: "external_directory", resource: "~/.config/opencode/skills/*", effect: allow }
  - { action: "external_directory", resource: "~/src/agent-skills/skills/*", effect: allow }
  - { action: "edit", resource: "~/.agents/skills/*", effect: deny }
  - { action: "edit", resource: "~/.claude/skills/*", effect: deny }
  - { action: "edit", resource: "~/.config/opencode/skills/*", effect: deny }
  - { action: "edit", resource: "~/src/agent-skills/skills/*", effect: deny }
---

Follow the brief you are given.
Use the tracker CLI for every tracker read and write; if it fails, report the failure and stop.
