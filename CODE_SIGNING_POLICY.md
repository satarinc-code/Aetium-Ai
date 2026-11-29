# Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

> Status: application to SignPath Foundation pending. Until it is approved, release installers are unsigned or signed with the project's self-signed certificate (`windows/signing/Aetium-CodeSign.cer`).

Windows installers of Aetium (`Aetium-Setup-<version>.exe` and `Aetium-Portable-<version>.exe`) published on
[GitHub Releases](https://github.com/satarinc-code/Aetium-Ai/releases) are built from this repository by
GitHub Actions on GitHub-hosted runners (`.github/workflows/release.yml`) and then signed through SignPath.
Only binaries built from this repository's source are signed. Third-party programs that the installer downloads
(Python, Ollama, Microsoft Edge WebView2, AI model files) are not signed by this project; they keep their own publishers' signatures.

## Team roles

- Committers and reviewers: [repository owner and collaborators](https://github.com/satarinc-code/Aetium-Ai/graphs/contributors) — [@satarinc-code](https://github.com/satarinc-code)
- Approvers: [@satarinc-code](https://github.com/satarinc-code)

Changes from people outside the team are reviewed by a committer before they are merged. Every signing request is approved manually by an approver.
All team members use multi-factor authentication for GitHub and SignPath.

## Privacy policy

See [PRIVACY.md](PRIVACY.md). In short: Aetium runs locally, has no telemetry, and only contacts other networked
systems for the features listed there (web search, update checks, optional cloud AI), each of which can be turned off.
