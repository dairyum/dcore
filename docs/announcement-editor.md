# Live Discord preview and announcement drafts

The dashboard's **Embed Builder** now uses a shared Discord-style message preview
with Markdown, links, code blocks, spoilers, custom emojis, fields, images,
author/footer details and timestamps. Desktop/mobile sizing and dark/light themes
help inspect wrapping. Fonts, theme details and some Discord client rendering
behaviors can vary; this is a local renderer, not an embedded Discord client.
Field values intentionally do not render heading syntax as large headers.

In **Server Settings → Role menus**, edit title, description and menu style while
watching the preview. Pending role labels/emojis appear before they are added.
Clicking preview buttons or checkboxes only changes local preview state; it does
not assign roles. **Save menu changes** persists metadata and updates an already
posted menu through the existing backend. The existing Add/Post actions remain
separate. Buttons are arranged in rows of up to five, matching the role-menu payload.

In **Embed Builder → Write an announcement with AI**, choose a channel in a server
you manage, enter exactly three factual points and select a tone. The backend uses
the existing OpenCode chat-completions provider and `CHAT_MODEL` configuration.
Ensure `OPENCODE_API_KEY` is present in the dashboard process environment.

The model returns a validated English embed draft. **Use in editor** imports it
without sending anything, and **Discard draft** removes the suggestion. Review and
edit the imported draft before using the existing Send button. The draft endpoint
requires a Discord login and Manage Server access, limits requests to one per
30 seconds, and honors the existing bot-owner cooldown exemption. It never sends
to Discord or stores a chat conversation. Provider/model failures are displayed
as errors rather than silently replacing AI output with template text.

Editor sending validates per-field and aggregate Discord limits instead of
silently trimming text. URLs must use HTTP(S), imported JSON is type-checked, and
unintended mentions are disabled in outgoing editor messages. Empty field names
and values use the same zero-width placeholder in the preview and the payload.

Deployment: run `npm run build` in `dashboard`, then restart the dashboard server.
No new bot commands or Discord sync are needed for these two dashboard features.

Validation includes offline provider/permission/error tests, the actual send-route
validation, and Playwright checks for live text changes, themes, mobile sizing,
draft import and role-menu interaction without Discord sends or role updates.
The AI provider was mocked in tests; production generation uses the configured key.

Discord format reference:
https://support.discord.com/hc/en-us/articles/210298617-Markdown-Text-101-Chat-Formatting-Bold-Italic-Underline
