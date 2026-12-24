"""How well-known developer tools and services are spelled, for finding the ones that Talkies keeps
misspelling (misspelled.py). Written down from general knowledge and, for the AI coding tools, from
public lists of them (the "awesome" lists of AI developer tools and command line agents on GitHub),
never from anybody's dictations.

Only names that nobody says for anything else: "Linear", "Notion", "Slack" and "Cursor" can't be
told from the words, nor "Cline", "Kiro" and "Junie" from people (Kline, Kira, Janie), and one
mistaken for the other would be worse than a misspelling. Nothing here changes a dictation by
itself: the user is asked first.
"""

from __future__ import annotations

_NAMES = (
    "AGENTS.md, Aider, Airtable, Algolia, Ansible, Anthropic, Astro.js, Auth0, axios, Azure "
    "DevOps, BigQuery, Bitbucket, BullMQ, Caddyfile, ChatGPT, CircleCI, Claude Code, CLAUDE.md, "
    "ClickHouse, ClickUp, Cloudflare, Cloudinary, CockroachDB, Codebuff, Codeium, CodePen, "
    "CodeRabbit, CodeSandbox, Codex, Codex CLI, CUDA, Cursor CLI, Databricks, Datadog, Deepgram, "
    "DeepSeek, DigitalOcean, Django, Docker Compose, Docusaurus, DuckDB, DynamoDB, Elasticsearch, "
    "ElevenLabs, esbuild, ESLint, ExpressJS, FastAPI, FFmpeg, FigJam, Figma, Firebase, Firestore, "
    "Fly.io, Gemini CLI, Gemini Code Assist, GEMINI.md, Ghostty, GitButler, GitHub, GitHub "
    "Actions, GitHub Copilot, GitLab, Gradle, Grafana, GraphQL, Greptile, Grok, Groq, Gunicorn, "
    "HashiCorp, Heroku, Homebrew, HubSpot, Hugging Face, IntelliJ, Istio, Jenkins, JetBrains, "
    "Jira, Jotai, Jupyter, Kafka, Keycloak, Kibana, Kilo Code, Knex, Kotlin, kubectl, Kubernetes, "
    "LangChain, LangGraph, LangSmith, Laravel, LiteLLM, llama.cpp, LlamaIndex, LM Studio, "
    "Mailchimp, Mapbox, MariaDB, Matplotlib, Mermaid.js, Metabase, Milvus, Mixpanel, MongoDB, "
    "MySQL, Neovim, Netlify, Next.js, Nginx, NumPy, Nuxt, Ollama, OpenAI, OpenAPI, OpenClaw, "
    "OpenCode, OpenHands, OpenRouter, OpenTelemetry, PagerDuty, pandas, pgvector, Phind, "
    "Pinecone, Plandex, pnpm, Podman, Postgres, PostgreSQL, PostHog, PowerShell, Prisma, "
    "Prometheus, Pulumi, PyCharm, Pydantic, pytest, PyTorch, Qdrant, Qwen, RabbitMQ, Raycast, "
    "React Native, Redis, Redshift, Replit, Rollup, Roo Code, Salesforce, SendGrid, shadcn, "
    "Shopify, SKILL.md, Solr, SonarQube, Sourcegraph, Splunk, SQLAlchemy, SQLite, Streamlit, "
    "Supabase, SvelteKit, SWE-agent, SwiftUI, systemd, Tabnine, Tailscale, Tailwind, Tailwind "
    "CSS, Talkies, Tauri, TensorFlow, Terraform, Tiptap, tmux, Trello, tRPC, Turborepo, Twilio, "
    "TypeORM, TypeScript, Typesense, Uvicorn, Vercel, Visual Studio Code, Vitest, vLLM, VS Code, "
    "Vue.js, Vuex, WebAssembly, Webflow, Webpack, WebRTC, WebSocket, WhatsApp, WireGuard, "
    "WordPress, Xcode, YouTube, Zapier, Zendesk, Zustand"
)
TOOL_NAMES = tuple(_NAMES.split(", "))

# These mean something else when said as two words: "open code and look", "click up here", "an open
# API", "the web flow". "Git hub" and "type script" can hardly be anything but the names.
_ALSO_SAID = (
    "ClickUp, CodeSandbox, Homebrew, OpenAPI, OpenCode, OpenHands, Raycast, Rollup, Salesforce, "
    "Webflow"
)
ALSO_SAID = frozenset(_ALSO_SAID.split(", "))
# The word before tells which is meant ("in click up", "to click up"), except for these: "with open
# code" and "an open API" are said of both.
UNTOLD = frozenset({"OpenAPI", "OpenCode", "OpenHands"})
# Never "a click up" or "the click up" but for the tool. "The sales force" is one of people.
AFTER_THE = frozenset({"ClickUp"})
