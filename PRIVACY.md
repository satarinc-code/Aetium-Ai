# Privacy policy

Aetium is a personal AI assistant that runs on your own computer. It has no telemetry, no analytics, and no account with us.
Your chats, files and settings stay in the Aetium folder on your computer (`%USERPROFILE%\Aetium`).

Aetium connects to other networked systems only in these cases:

| When | Where it connects | What is sent | How to turn it off |
|---|---|---|---|
| Installing | python.org, ollama.com, Microsoft (WebView2), the AI model registry | Normal download requests | Install those programs yourself beforehand |
| Web search (on by default) | DuckDuckGo, or your own SearXNG server | The search query and pages you ask it to read | `ENABLE_WEB=false` or `SEARCH_ENGINE=off` in `.env`, or Settings |
| Update check (on by default) | GitHub Releases of this repository | A normal download request for `latest.json` | `AUTO_UPDATE=false` in `.env` |
| PC Doctor network test (only when you run it) | Resolves www.google.com and fetches Microsoft's connectivity test page | Nothing about you | Don't run the network check |
| Tools you add yourself (MCP servers, OpenAPI tools) | The servers you configure | What you ask those tools to do | Remove the tool |
| Google Drive sync (only if you connect your Google account) | Google Drive (hidden app data folder of your own account) | Your synced data, encrypted with your sync password | Don't connect Google, or disconnect it in Settings (details below) |
| Cloud AI (only if you add an API key) | Anthropic or the OpenAI-compatible server you configure | Your messages to the AI | Leave the API key empty (default is the local model) |

Third-party privacy policies: [DuckDuckGo](https://duckduckgo.com/privacy), [GitHub](https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement),
[Anthropic](https://www.anthropic.com/legal/privacy), [Ollama](https://ollama.com/privacy), [Google](https://policies.google.com/privacy).

To remove Aetium, use "Uninstall Aetium" in the Start Menu.

## Google Drive sync

- **What it accesses:** only files and folders Aetium itself creates (`drive.file` scope: a visible "Aetium" folder with "ซิงก์" (sync) and "สำรอง" (backup) subfolders) and its hidden app folder (`drive.appdata` scope). It cannot see, read or change any other file in your Drive.
- **What it stores there:** your Aetium memories, skills, chats and backups, encrypted on your computer with your sync passphrase before upload. Google and the developer cannot read them.
- **Sharing:** nothing is sent to the developer or any third party. Data moves only between your devices and your own Google Drive.
- **Tokens:** the Google sign-in token is kept in the encrypted vault on your device.
- **Removing access:** disconnect in Aetium (Settings > ข้อมูลของฉัน) or at https://myaccount.google.com/permissions. Deleting the app's hidden data is available in Google Drive > Settings > Manage apps.

Use of information received from Google APIs adheres to the Google API Services User Data Policy, including the Limited Use requirements.
