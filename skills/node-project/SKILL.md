---
name: node-project
description: JavaScript or TypeScript projects on Node 18 with node:test acceptance tests
playbooks: generic
roles: implementer, qa, architect
---
- Node 18, ES modules (`"type": "module"` in package.json). No network installs: only node built-ins and TypeScript are available.
- Tests: `tests/sN/test_*.js` using `import test from "node:test"` and `import assert from "node:assert/strict"`; run with `["node", "--test", "tests/sN/"]`.
- TypeScript: provide tsconfig.json with outDir dist; tests import the compiled dist/*.js.
