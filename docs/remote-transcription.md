# Remote transcription over Tailscale

Run Whisper on a home server and dictate from a laptop. The laptop keeps the hotkey, microphone
and paste; each recording is sent to the server, transcribed there and the text comes back.

Traffic only ever travels over your [Tailscale](https://tailscale.com) tailnet, at home and away:

- The server binds to its Tailscale IP only (`--serve-host tailscale`), so it cannot be reached
  from the LAN or the internet.
- The client refuses any server address that does not resolve to a Tailscale address
  (`100.64.0.0/10` or `fd7a:115c:a1e0::/48`) and connects to the address it checked.
- Every request carries a shared API key, so another device on the tailnet cannot use the server
  without it.

When the server cannot be reached (Tailscale off, server asleep), the laptop transcribes locally
and tries the server again after `retry_after` seconds.

## 1. Tailscale on both machines

Install Tailscale on the server and the laptop, sign both in to the same tailnet and turn on
MagicDNS (the default). Note the server's machine name, for example `homeserver`.

```bash
tailscale status          # both machines listed
tailscale ip -4           # on the server: a 100.x address
```

## 2. The server (Linux)

Install whisper-local as usual (`packaging/linux/README.md`, or `pip install whisper-local`).
Choose the model in the server's own `~/.config/whisperkey/user_settings.yaml`; it decides the
model, device (`cuda` if it has a GPU) and hotwords for every client:

```yaml
whisper:
    model: large-v3-turbo
    device: cuda
    compute_type: float16
    hotwords: ["Power BI", "DAX", "TMDL"]
```

Create an API key and keep it out of the settings file:

```bash
mkdir -p ~/.config/whisperkey
echo "WHISPER_LOCAL_API_KEY=$(openssl rand -hex 32)" > ~/.config/whisperkey/server.env
chmod 600 ~/.config/whisperkey/server.env
cat ~/.config/whisperkey/server.env      # copy the key for the laptop
```

Try it in the foreground first:

```bash
set -a; . ~/.config/whisperkey/server.env; set +a
whisper-local --serve --serve-host tailscale
```

Then run it as a service that starts at boot:

```bash
cp packaging/linux/whisper-local-server.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now whisper-local-server
sudo loginctl enable-linger "$USER"      # keep it running when you are logged out
journalctl --user -u whisper-local-server -f
```

The server refuses to listen on any non-loopback address without `WHISPER_LOCAL_API_KEY` set.

## 3. The laptop

Set the key as a user environment variable (Windows PowerShell shown), then restart Whisper Local:

```powershell
[Environment]::SetEnvironmentVariable('WHISPER_LOCAL_API_KEY', '<key from the server>', 'User')
```

Turn remote transcription on in `user_settings.yaml`:

```yaml
whisper:
    remote:
        enabled: true
        url: http://homeserver:7777
```

Leave `require_tailscale: true`. With it off, the client would send audio to whatever the URL
resolves to, including a plain LAN or public address.

At startup the console shows `🌐 Remote transcription: http://homeserver:7777 (Tailscale only,
local fallback on)`. Each dictation then prints `✓ Transcribed (remote, 0.8s)`, or
`↩ Transcribing locally (...)` with the reason when it fell back.

## Settings

All under `whisper.remote`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Send recordings to the server |
| `url` | `""` | Server URL; MagicDNS name or 100.x IP |
| `api_key` | `""` | Used only when `WHISPER_LOCAL_API_KEY` is not set |
| `require_tailscale` | `true` | Refuse servers that are not on the tailnet |
| `fallback_to_local` | `true` | Transcribe locally when the server fails; keeps the local model loaded |
| `connect_timeout` | `2` | Seconds to wait for the server to accept the connection |
| `timeout` | `30` | Seconds to wait for the transcription |
| `retry_after` | `60` | Seconds to skip the server after a failure |

## Limits

- The server's settings choose the model and hotwords; the laptop's model menu only changes its
  local fallback model.
- The laptop's language, initial prompt and smart prompt (selected text) are sent with each
  recording. The translate task is not; the server always transcribes.
- The server handles one recording at a time.
- Your work machine may have rules about sending audio to a personal server, or about installing
  Tailscale. Check them first.

## Troubleshooting

| Message | Cause |
| --- | --- |
| `Could not resolve 'homeserver'` | Tailscale is off on the laptop, or MagicDNS is disabled |
| `... is not a Tailscale address` | The URL points at a LAN or public address; use the MagicDNS name or 100.x IP |
| `could not connect ... (timed out)` | Server offline or the service is not running |
| `server rejected the API key` | `WHISPER_LOCAL_API_KEY` differs between laptop and server, or the app was started before it was set |
