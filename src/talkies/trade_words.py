"""Words developers use that the system's word list doesn't have, all lowercase: right as they are,
however often they come up, so never a name that was misheard (misspelled.py).

A login standard is not a misheard login company, nor a cloud's command an AI tool. Written down
from general knowledge, never from anybody's dictations. Names of products are in tool_names.py.
"""

from __future__ import annotations

from .project_terms import one_of

TRADE_WORDS = one_of(
    # Signing in, and what is sent over a network.
    "auth oauth oidc openid saml ldap kerberos webauthn passkey passkeys authn authz async sync"
    " webhook webhooks http https grpc protobuf protobufs mqtt smtp imap"
    " pop3 ftp sftp ipv4 ipv6 cidr subnet subnets hostname hostnames localhost nameserver"
    " nameservers loopback cors csrf xss ssrf jwks jwts cookie cookies"
    # Commands.
    " sudo chmod chown grep egrep fgrep ripgrep curl wget rsync mkdir rmdir xargs crontab nohup"
    " lsof netstat ifconfig traceroute nslookup systemctl journalctl gcloud gsutil awscli eksctl"
    " kubeadm kubeconfig minikube virtualenv venv pipx conda pyenv rustc rustup cargo clippy"
    " rustfmt gofmt golang javac clang cmake makefile makefiles dockerfile dockerfiles"
    " docstring docstrings shebang stdin stdout stderr stdio argv kwargs args env envs dotenv"
    # Files and formats.
    " webpage webpages addr"
    " readme changelog changelogs favicon favicons json jsonl yaml toml html css scss csv tsv pdf"
    " pdfs svg svgs jpeg jpegs webp gitignore dockerignore lockfile lockfiles tarball tarballs"
    " gzip symlink symlinks symlinked filename filenames filepath filepaths filesystem filesystems"
    " markdown frontmatter plaintext rawtext base64 utf8 ascii unicode"
    # Code.
    " repo repos monorepo monorepos codebase codebases diff diffs refactor refactors refactored"
    " refactoring linter linters linting lint config configs param params enum enums struct structs"
    " mutex mutexes regex regexes boolean booleans callback callbacks parser parsers util utils"
    " int ints uint float32 float64 bigint varchar nullable nullish iterable iterables iterator"
    " iterators tuple tuples namespace namespaces typedef typedefs typecheck typechecker"
    " typechecking subclass subclasses superclass metaclass singleton mixin mixins closure closures"
    " async await coroutine coroutines goroutine goroutines semaphore semaphores deadlock deadlocks"
    " bytecode opcode opcodes transpile transpiler polyfill polyfills shim shims stacktrace"
    " stacktraces traceback tracebacks backtrace backtraces breakpoint breakpoints heisenbug"
    " hardcode hardcoded boilerplate wrapper wrappers getter getters setter setters initializer"
    " serializer serializers deserialize deserializer memoize memoized memoization debounce"
    " debounced throttle idempotent idempotency upsert upserts dedupe deduped deduping"
    # Working with git, and shipping.
    " rebase rebased rebasing unstaged uncommitted untracked cherrypick changeset changesets"
    " worktree worktrees submodule submodules subtree gitops devops mlops sre prod preprod staging"
    " dev devs rollout rollouts rollback rollbacks hotfix hotfixes canary cron crons cronjob"
    " cronjobs autoscale autoscaler autoscaling failover uptime downtime healthcheck healthchecks"
    " postmortem postmortems runbook runbooks kubelet kubelets sidecar sidecars daemonset"
    " daemonsets statefulset statefulsets configmap configmaps serverless multitenant"
    # Data and models.
    " schema schemas dataset datasets dataframe dataframes datastore datastores datatype datatypes"
    " timestamp timestamps timezone timezones metadata tokenizer tokenizers tokenize tokenized"
    " embedding embeddings reranker rerankers reranking chatbot chatbots multimodal finetune"
    " finetuned finetuning logits softmax backprop hyperparameter hyperparameters quantized"
    " quantization inferencing subagent subagents agentic llm llms vlm gpu gpus cpu cpus tpu"
    " leaderboard leaderboards readout readouts heatmap heatmaps scorecard scorecards infographic"
    " infographics dashboard dashboards sparkline sparklines histogram histograms analytics"
    # What a program looks like.
    " frontend backend fullstack middleware runtime runtimes tooltip tooltips dropdown dropdowns"
    " navbar navbars sidebar sidebars popup popups popover popovers modal modals checkbox"
    " checkboxes textarea textbox combobox viewport viewports breadcrumb breadcrumbs kanban"
    " wireframe wireframes mockup mockups skeuomorphic flexbox iframe iframes onclick"
    " keypress keydown keyup keybinding keybindings touchpad trackpad colour colours gridlines"
    # Everyday, but newer than most word lists.
    " demo demos doc docs app apps admin admins paid onboarding offboarding scalable scalability"
    " realtime deployable emoji emojis meme memes blog blogs vlog vlogs wifi url urls uri uris api"
    " apis sdk sdks cli clis repro repros todo todos faq faqs freemium paywall paywalls fintech"
    " crowdsource crowdsourced screencast screencasts livestream livestreams webinar webinars"
    # Spoken.
    " gonna wanna gotta kinda sorta dunno lemme gimme okay yeah yep nope hmm haha"
)

# Of audio and video work, and what a recogniser makes of Codex. The word before tells which:
# "with codecs" is hardly ever said of the first (tried on public comments).
CODECS = one_of("codec codecs")
# Words, brands and people as near to a tool's name as its misspellings are: Jennings and Jenkins,
# Sybase and Supabase. Offered for it, but only the user can say. Found by looking up the 20,000
# most used words of the web.
NEAR_A_TOOL = CODECS | one_of(
    "adler atari forrester grande jennings kelkoo knox nightlife regis sandisk shapiro sybase tori"
    " turin valium"
)
