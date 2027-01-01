# GWAY webOS TV

`tv` (also available as `gway-tv`) controls webOS TVs, with **YouTube navigation**,
**verified HDMI switching**, and **native TV screenshots**. It uses
[bscpylgtv](https://github.com/chros73/bscpylgtv) for the webOS
protocol and keeps a short-lived connection for each command.

## Install

Python 3.11+ and [uv](https://docs.astral.sh/uv/) are required for this installation:

```sh
git clone https://github.com/arthexis/gway-webos-tv.git
cd gway-webos-tv
./scripts/install.sh
tv --help
man tv
```

The installer uses an isolated uv tool environment and installs a matching man
page under `~/.local/share/man/man1`. Keep `~/.local/bin` on PATH.

YouTube navigation also needs local OCR. On Debian/Raspberry Pi OS:

```sh
sudo apt-get install tesseract-ocr tesseract-ocr-eng
```

## YouTube and quick captures

```sh
tv youtube                        # switch apps and select the first saved profile if shown
tv youtube search "chatgpt"        # also works from another app or an older search
tv youtube search openai codex     # unquoted words are joined with spaces
tv sc                             # native TV capture saved privately under ~/screenshots
tv sc capture.jpg                 # refuses overwrite and checks the actual image format
tv --json youtube search "chatgpt"
tv yt                             # short form of youtube
tv yts "chatgpt"                   # direct shortcut for youtube search
```

### Random YouTube discovery (external services)

```sh
tv youtube random                                  # random-video.com, broad archived catalog
tv yt random --service ytroulette                  # YTRoulette catalog
tv youtube random --service ytroulette --category music
tv youtube random --service obscuretube            # obscure / low-view catalog
tv --json youtube random --service ytroulette --category zero
```

`youtube random` (alias `yt r`) opens the selected **external randomizer website**
in the paired TV's web browser using the existing saved pairing and verifies
that the browser is in the foreground. It does **not** parse third-party page
content or claim to play a specific video inside the native YouTube app.
The result explicitly reports `browser_verified=true` and
`video_verified=false`; actual video selection, playback and browser
compatibility require a live check. The random selection is performed by the
service from its own catalog, **not** uniformly across every video on YouTube.

Services are a fixed allowlist: `random-video` (default), `ytroulette`,
and `obscuretube`. The `--category music|sports|gaming|zero` option is
supported only for YTRoulette, via the provider's published category pages.
Invalid service/category combinations fail *before* any TV connection.
Other site-specific options (such as year, views or language) are intentionally
not passed through without a documented stable URL/API contract.

`youtube`/`yt` and `search`/`s` can be mixed: `tv youtube s "chatgpt"` and
`tv yt search "chatgpt"` run the same workflow as the full command.

YouTube commands recognize the classic English/Spanish TV interface from native
captures using local Tesseract OCR. They select the first **saved** account only
when the profile chooser is visible. New-account login, QR codes, and account
challenges require manual completion. The commands preserve an already selected
profile, and search stops on the verified results page without opening a video.

Search clears the old query and operates YouTube's own on-screen keyboard: on
the tested TV, the text-entry API acknowledged text without displaying it.
Upward movement goes through a column without vowels or N, avoiding their
accent popups. Intermediate movements run continuously; captures check the
destination and the completed query rather than grey autocomplete fragments.
Queries support a-z, ñ, digits, spaces, and hyphens, up to 120 characters.
`--wait` controls each screen-readiness deadline (default 30 seconds); typing a
long query can take longer. Unknown layouts or unconfirmed changes return an
error with a private diagnostic capture instead of reporting success.

Ordinary commands never pair or grant permissions automatically. After updating
an older installation, run `tv pair` if remote-button permissions are missing.
The screenshot commands do not need OCR and reuse the native `tv/executeOneShot`
capture path, URL checks, format checks, certificate pin, and owner-only files.

## Pair and control

Use a unique TV address on the LAN. Examples use a documentation address:

```sh
gway-tv --host 192.0.2.50 pair    # approve the TV's connection prompt
gway-tv status
gway-tv inputs
gway-tv hdmi 2                  # waits for HDMI 2 to become the foreground app
gway-tv screenshot              # native TV capture saved under ~/screenshots
gway-tv screenshot capture.jpg
gway-tv apps
gway-tv launch com.webos.app.browser
gway-tv --json status
```

`hdmi` and `launch` return success only after the TV confirms the expected
foreground app. A TV that acknowledges a request but never changes foreground
returns an error. Use `--wait 60` after either command for a slow app.

Screenshots come from the TV's `tv/executeOneShot` API. They can capture the HDMI
image sent by GWAY as well as TV-rendered content supported by the firmware.
The tested TV returns **960×540 JPEG**. Protected video can be excluded by the
TV. The CLI checks the actual format and never labels JPEG bytes as PNG.

## Grouped CLI commands (A1–A3)

The canonical commands group related operations without adding another executable:

```sh
tv apps list
tv apps launch com.webos.app.browser
tv inputs list
tv inputs select 2 --wait 60
tv screen capture
tv screen capture capture.jpg
tv --json inputs list
tv --json inputs select 2
tv --json screen capture capture.jpg
```

Existing `tv apps`, `tv launch`, `tv inputs`, `tv hdmi`, `tv screenshot`,
and `tv sc` remain supported with the same arguments, behavior, and JSON
result shapes. `tv` and `gway-tv` still share the same entrypoint.

## Pairing code and YouTube aliases (A4)

`tv pair code` is the canonical form of `tv pair --code`. Both open the
same local interactive pairing window. For security, both reject `--json`
and non-interactive output; the code is never returned as machine-readable
output. Plain `tv pair` continues to perform normal TV pairing.

`tv youtube`, `tv yt`, `tv youtube search QUERY`, `tv yt s QUERY`, and
`tv yts QUERY` remain supported. The search aliases share the same
validation and execution handler, including `--json` results.

## Federated MCP provider

The node-local `webos-mcp` stdio executable implements the existing MCP
JSON-RPC provider contract (`initialize`, `tools/list`, `tools/call`).
GWay federation exposes the three local tools as `webos__read`,
`webos__execute` and `webos__capture` on the registered node.

- `capture` requires execute scope and takes no local arguments. Call
  `webos__capture` with `{"node":"gway-001"}` for one private MCP JPEG.
  A validated JPEG up to 140,000 bytes passes through unchanged. PNGs and
  larger frames are converted to fit the gateway limit. No file is saved.
  Use `execute` with `screen.capture` to keep the native file instead.
- `read`: `status`, `inputs.list`, `apps.list`.
- `execute`: `inputs.select`, `apps.launch`, `screen.capture`,
  `youtube.open`, `youtube.search`, `youtube.random`.
- `pair` and `pair.code` are intentionally not exposed, and arbitrary
  shell commands are rejected.

**Security boundary:** Run `webos-mcp` only as a trusted node-local provider
behind the existing authenticated GWay federation. Watchtower enforces OAuth
scope from the read-only/execute classification before forwarding. The local
stdio provider is not an OAuth endpoint; direct access to its process must be
restricted by the node deployment. Registration is managed by the normal Ansible installation.


The normal Ansible installation registers the provider in the existing
root-owned node registry at `/etc/gway-mcp-providers/webos.json`.
It uses the installed application Python environment and publishes the
verified manifest atomically; no separate provider activation is required.

**Scope contract:** The live Watchtower federation advertises `gway:read`
for read-classified tools and `gway:execute` for execute-classified tools.
The provider follows those effective scopes rather than introducing a new
`gway:remote` scope. Watchtower must still enforce these scopes before
forwarding. Remote capture paths are not accepted; only the existing default local
screenshot destination is used.

## MCP deployment

The existing `ansible/deploy.yml` installs and registers the node-owned
WebOS MCP provider as part of the normal application deployment. The provider
uses the application's Python environment, a root-owned launcher, and an
atomically published manifest. The node remains authoritative for its tools
and the existing Watchtower federation enforces the corresponding scopes.

## Pairing state and compatibility

The default state file is `$XDG_STATE_HOME/gway-webos-tv/device.json`, falling
back to `~/.local/state/gway-webos-tv/device.json`. Select another file with
`--state PATH` or `GWAY_TV_STATE`. A sole existing JSON pairing under
`$XDG_STATE_HOME/webos-tv/` is reused in place, including the initial GWAY pairing
format. No key needs to be copied into the checkout or supplied on the command line.

Keys are written atomically with mode `0600`. Captured images also use `0600`,
and image URLs are never printed. Keep keys and screenshots outside this repo.

Pairing requests only the permissions needed by these tools, including
`CONTROL_DISPLAY` for native screenshots.
`CONTROL_INPUT_TEXT` and `CONTROL_MOUSE_AND_KEYBOARD` enable text and button input.
If an older pairing lacks permissions,
run `pair` again. Normal status/control commands never initiate pairing or wake
the TV. The tool checks the saved certificate fingerprint before authentication
and pins the SDK's TLS connection to that certificate. A changed certificate
fails closed. The paired model is checked before sending control commands.

When the same TV moves to a different address, use `--host NEW_ADDRESS` with
the existing state file. Run `pair` with that override to persist the new address.
Use a separate `--state` file to pair another TV.

The adapter supports bscpylgtv 0.5.x, disables state subscriptions and its
default SQLite storage, and supplies a pinned SSL context through its
`_ssl_context` compatibility hook. Local TLS tests exercise the real dependency.
The CLI installer does not install the optional event bridge, change the
router, or alter kiosk rendering.

## Development

See [the lab TV developer reference](docs/lab-tv.md) for the tested device,
developer connection, and known limitations.

The `apps/remote-test` developer app displays key events from the TV remote or
keyboard without suppressing their default behavior. An optional TLS event
bridge allows the app to send button codes directly to this host. The bridge
accepts only paired button events; it does not execute actions. The TV must
resolve the bridge hostname and trust its TLS certificate. Provisioning is
deployment-specific; see the lab reference for the current host's setup.

Start the bridge on the intended interface with a trusted certificate and key:

```sh
./run.sh event-bridge.py --listen LOCAL_ADDRESS --cert CERT_PATH --key KEY_PATH
```

The TV app's `wss://` endpoint is configured at packaging time and is not
displayed. On the bridge host, run `tv pair --code` in a private interactive terminal
to generate a six-digit code (or use `./run.sh pair-event-bridge.py`). Enter it on the TV with the number buttons and press OK;
Back erases a digit. If the dialog is closed while disconnected, press OK to
open it. Codes expire after two minutes, are single-use, and allow at most five
attempts. The bridge stores a salted hash only during the pairing window. The
app stores its device credential in local storage; the bridge retains only its
hash in owner-only state. A new pairing replaces that credential. The Watchtower
pairing command has a dedicated credential and can only open a pairing window;
it does not execute other commands. Keep all credentials and private keys out
of this repository. The TV verifies the TLS certificate.

After a button press, run `./run.sh name-remote-button.py` to review and name
the most recent event (within five minutes). Names are stored privately under
`~/.config/gway-webos-tv/`. The bridge returns the saved override for each press,
and the TV app uses its built-in label when no override exists. Changes apply on
the next press without reconnecting. The screenshot-based fallback remains available as
`./run.sh name-remote-button.py --ocr --host TV_ADDRESS` and requires Tesseract.
System-handled keys may not reach the app, or may exit it before registration.

Use `./run.sh SCRIPT [ARG ...]` to run Python or shell scripts from `scripts/`
with the repository virtual environment on the path, without activating it.

For the lab app, `./run.sh tv-app.py` builds an IPK in `dist/webos-apps/` using
the endpoint in the private local `~/.config/gway-webos-tv/app-build.json` file
(`{"bridge_url": "wss://example.test/path"}`). It stages a copy and leaves
source files untouched. Existing packages are preserved unless `--replace` is
provided. Check the current TV without installing, or explicitly install and
launch, with:

```sh
./run.sh tv-app.py --check --host TV_ADDRESS
./run.sh tv-app.py --install --launch --replace --host TV_ADDRESS
./run.sh tv-app.py gway-monitor --install --replace --host TV_ADDRESS
./run.sh tv-app.py remote-test gway-monitor --install --replace --host TV_ADDRESS
./run.sh tv-app.py all --install --replace --host TV_ADDRESS
```

The check compares the developer profile's address and reported model with the
certificate-pinned TV connection. It does not independently attest the SSH host
key. `--install` changes the TV; `--launch` also changes the foreground app and requires exactly one selected app. With no app argument, `remote-test` remains the default. `all` selects every app directory in `apps/`.

### Package lifetime

Build-only runs retain their IPK. During installation, use an explicit
`--output-dir` to keep a separate copy. `--replace` applies only to published
outputs. Installation requires a clean Git revision. Ordinary installs require a version change.
An already installed version cannot prove that this build replaced it.
The pinned TV app list must confirm the intended ID and version after the
installer succeeds. The digest identifies the local input. The TV does
not attest the installed bytes.

Under `$XDG_STATE_HOME/gway-webos-tv/installs/<tv-pin>/<app-id>/` (default state root
`~/.local/state`), one private pending IPK and its metadata survive an
unconfirmed install. Retry the same revision and identical package or review
the pending files manually if the TV or build has changed. A lock excludes
concurrent installs of that app on that TV. Verified receipts include the revision,
SHA-256, size, version and timestamp. The tool syncs the receipt before
removing the pending copy. Keep rollback releases in a separate release store.

For a same-version replacement, explicitly authorize a single app with
`--install --host TV_ADDRESS --reinstall-sha256 IPK_SHA256 --tv-pin TV_SHA256`.
Use lowercase hex. Supply `--reinstall-ipk PATH` to reuse the separately
approved build from this revision. Otherwise the rebuild must match exactly.
The paired TV comes from the selected local pairing (GWAY_TV_STATE).
A missing adapter prevents upload. There is no fallback to ordinary install.

The host must provision a trusted root-owned executable at
`/usr/local/libexec/gway-webos-verified-install`. This repo does not ship it.
It receives JSON on stdin containing package path, host, device, app_id,
version, revision, sha256, tv_pin and a fresh attempt nonce. Before installing
it must verify the package digest, embedded metadata and build provenance,
and authenticate the developer endpoint against the paired TV identity.
It must install those exact bytes, wait for completion and independently
verify installed content against the approved payload on that same device.
If any check is unsupported or uncertain it must fail. Only after readback,
return exit zero and a JSON object echoing app_id, version, revision, sha256,
tv_pin and attempt with result installed_and_read_back plus readback_sha256
computed from the installed app. The tool compares that digest against an
independent release approval at `/etc/gway-webos/releases/<IPK_SHA256>.json`.
This root-owned JSON object contains only app_id, version, revision, sha256
and payload_sha256. Both files and their parent directories must be root-owned
and protected against group and other writes. The release authority and
adapter must hash the same canonical inventory of all installed app files.
Sort regular files by their relative UTF-8 POSIX path bytes and hash the
concatenation of each path, a zero byte and the raw 32-byte SHA-256 of
that file. Reject links, duplicate paths and unreadable trees. Keep approval
generation independent of installation. Use `python scripts/webos-payload.py ROOT`
on each immutable snapshot separately. The utility does not fetch TV data.
A version lookup
or successful upload alone is insufficient. The caller rechecks pairing,
app inventory and local bytes before syncing a receipt and releasing staging.

Exclude job directories, hosted CI build output and disposable tool caches
from backups. Keep receipts and requested outputs. Never sweep installed uv
tools, the active virtual environment, provider manifests or pairing state.
OCR frames travel in memory. Hard kills can leave private staging directories
for manual inspection.

For a TV already registered with the webOS CLI, retrieve its developer key and
check the connection interactively (enable Key Server in the TV's Developer
Mode app first):

```sh
./scripts/developer-connect.sh lab-tv
```

Enter the passphrase displayed on the TV at the prompt. The script defaults to
the user-local Node and webOS CLI paths used on this host, disables native Node
add-ons for ARM compatibility, and accepts `WEBOS_NODE_BIN` and `WEBOS_CLI_DIR`
overrides. The developer key is handled by the CLI, outside this checkout.

```sh
uv venv
uv pip install --python .venv/bin/python -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/python -m build
```

Tests use loopback TV emulators and temporary certificates, with no real-TV
credentials. Live acceptance on the operator's TV is kept separate from CI:
saved-key reconnection, HDMI selection plus foreground verification, and a
downloaded native screenshot should each be checked when changing the adapter.

### Monitor image roll

The Images channel shows up to ten recent sets of private images. Page Up/Down selects
channels; Left/Right moves between images and Up/Down changes sets. OK toggles
2× zoom; arrow keys pan while zoomed, and changing channels exits zoom. The paired monitor requests
images over its authenticated WSS connection. On the bridge host, explicitly
add an image with `./run.sh image-roll-add.py /absolute/path/to/image.png`.
Images are resized and stored privately in `~/.local/state/gway-webos-tv/image-roll`;
new sets evict older sets. A set continues while consecutive images are less than five minutes apart. They can be sensitive: every monitor credential
with `monitor.read` can view the roll. The optional `image-roll-hook.py` accepts
supported Codex PostToolUse image blocks and explicit output paths; support
varies by tool and execution path. No unconfigured directory scanning is done.

Folder import is configured by `~/.config/gway-webos-tv/image-folders.json`:
`{"folders":[{"path":"/absolute/folder","since":1700000000}]}`. Paths are
recursive; `since` is an optional Unix timestamp. The bridge imports stable PNG,
JPEG and WebP files when the Images channel polls, and remembers unchanged files.
Only configure folders whose contents may be displayed on the paired TV.

To enable the optional Codex hook, add the following to the user's
`~/.codex/config.toml`, replacing the two paths with the repository's Python
environment and checkout. Review and trust it in Codex Hooks. Some hosted
tools do not pass their image output to local hooks; folder import and explicit
addition remain available for those captures.

```toml
[[hooks.PostToolUse]]
matcher = ".*(imagegen|screenshot|view_image).*"
[[hooks.PostToolUse.hooks]]
type = "command"
command = "/absolute/repo/.venv/bin/python /absolute/repo/scripts/image-roll-hook.py"
async = true
timeout = 30
```
