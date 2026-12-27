# Modes for websites

In Modes, open a mode and add exact hostnames under Websites, separated by commas. For
example, use `mail.google.com` for a formal email mode and `github.com` for a mode that keeps
technical instructions as spoken. A hostname belongs to one mode. Adding it to another moves it.
The same rule can be used with a built-in mode.

The choice follows the shortcut held, the mode picked for the next dictation, the website,
the app, and then the default mode. It is chosen once when recording starts. The browser changing
while you speak does not change how the dictation is cleaned.

Entering a website allows Talkies to read the address of the browser window through macOS
Accessibility at the start of a dictation. Only recognized browser bundles are considered, and
only the window's document address is read. Talkies keeps the hostname just long enough to choose
the mode. It does not save the address, path, query, fragment, page text or browsing history.
No browser scripting permission is requested.

Browsers need to expose the focused window's document address. When a browser does not expose
it, Accessibility is unavailable, the window changes during the read, or you use Linux, Talkies
uses the app's mode or the default. A held shortcut and a mode picked by hand skip this read.
The automatic website choice is also skipped when answering a coding agent's question.

Rules match exactly. `github.com` does not match `gist.github.com` or `github.com.example.org`.
Add a separate rule for a subdomain. An address pasted on the Modes page is saved as its hostname,
for the whole website whatever comes after it. Wildcards and addresses with a name or password in
them are refused, and so is anything but a hostname in config.toml. International hostnames are normalized to their ASCII form.

For example, in config.toml:

```toml
[modes]
"Client email" = { level = "polished", sites = ["mail.google.com"] }
"Exact" = { sites = ["github.com"] }
```

Take everything out and the selective settings import carry these rules like other mode
settings. Importing another dictation app continues to leave its website activation behind.
Review the source app's exact matching semantics and add the hostnames here deliberately.

Tests use fake Accessibility responses for the permission, browser identity, focused-window and
fallback behavior. Live browser compatibility still needs a manual check on a packaged Mac app.
The document-address attribute is specified by
[Apple's Accessibility documentation](https://developer.apple.com/documentation/applicationservices/kaxdocumentattribute).
