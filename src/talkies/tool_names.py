"""How well-known developer tools and services are spelled, for finding the ones that Talkies keeps
misspelling (misspelled.py). Written down from general knowledge, never from anybody's dictations.

Only names that are no ordinary word: "Linear", "Notion", "Slack" and "Cursor" can't be told from
the words, and one mistaken for the other would be worse than a misspelling. Nothing here changes a
dictation by itself: the user is asked first.
"""

from __future__ import annotations

_NAMES = (
    "Airtable, Algolia, Ansible, Astro.js, Auth0, axios, Azure DevOps, BigQuery, Bitbucket, "
    "BullMQ, Caddyfile, ChatGPT, CircleCI, Claude Code, ClickHouse, ClickUp, Cloudflare, "
    "Cloudinary, CockroachDB, CodePen, CodeSandbox, CUDA, Databricks, Datadog, DeepSeek, "
    "Deepgram, DigitalOcean, Django, Docker Compose, Docusaurus, DuckDB, DynamoDB, Elasticsearch, "
    "ElevenLabs, ESLint, esbuild, ExpressJS, FastAPI, FFmpeg, Figma, FigJam, Firebase, Firestore, "
    "Fly.io, GitHub, GitHub Actions, GitHub Copilot, GitLab, Gradle, Grafana, GraphQL, Gunicorn, "
    "HashiCorp, Heroku, Homebrew, HubSpot, Hugging Face, IntelliJ, Istio, Jenkins, Jira, Jotai, "
    "JetBrains, Jupyter, Kafka, Keycloak, Kibana, Knex, Kotlin, kubectl, Kubernetes, LangChain, "
    "LangGraph, LangSmith, Laravel, LlamaIndex, LM Studio, Mailchimp, Mapbox, MariaDB, "
    "Matplotlib, Mermaid.js, Metabase, Milvus, Mixpanel, MongoDB, MySQL, Neovim, Netlify, "
    "Next.js, Nginx, NumPy, Nuxt, Ollama, OpenAI, OpenAPI, OpenRouter, OpenTelemetry, PagerDuty, "
    "pandas, pgvector, Pinecone, pnpm, Podman, PostHog, Postgres, PostgreSQL, PowerShell, Prisma, "
    "Prometheus, Pulumi, PyCharm, Pydantic, pytest, PyTorch, Qdrant, RabbitMQ, Raycast, React "
    "Native, Redis, Redshift, Rollup, Salesforce, SendGrid, Shopify, Solr, SonarQube, Splunk, "
    "SQLAlchemy, SQLite, Streamlit, Supabase, SvelteKit, SwiftUI, systemd, Tailwind, Tailwind "
    "CSS, Tailscale, Tauri, TensorFlow, Terraform, Tiptap, tmux, tRPC, Trello, Turborepo, Twilio, "
    "TypeORM, TypeScript, Typesense, Uvicorn, Vercel, Visual Studio Code, Vitest, VS Code, "
    "Vue.js, Vuex, WebAssembly, WebRTC, WebSocket, Webflow, Webpack, WhatsApp, WireGuard, "
    "WordPress, Xcode, YouTube, Zapier, Zendesk, Zustand"
)
TOOL_NAMES = tuple(_NAMES.split(", "))
