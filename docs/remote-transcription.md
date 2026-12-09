# Remote transcription on the home network

Run Whisper on a home server and dictate from a laptop. The laptop keeps the hotkey, microphone
and paste; each recording is sent to the server, transcribed there and the text comes back.

It is meant for use at home only. Away from home the server is not found and the laptop
transcribes locally, so nothing changes in how you dictate.

How audio is kept on the home network:

- The client refuses any server address that is not private (`192.168.x.x`, `10.x.x.x`,
  `172.16-31.x.x`, IPv6 unique-local) and connects to the address it checked, so audio never
  crosses the internet.
- On another network (a work VPN, a café) the same address can belong to a different machine. Before
  sending any audio, the client asks the server to sign a random nonce with the shared API key.
  Only your server can, so an impostor gets neither audio nor the key.
- Every transcription request also carries the key, so another device on the LAN cannot use the
  server without it.

When the server cannot be reached, the laptop transcribes locally and tries the server again after
`retry_after` seconds.

## 1. The server (Linux)

Give the server a fixed LAN address (a DHCP reservation on the router), for example
`192.168.1.20`.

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

Allow the port from the LAN only, and do not forward it on the router:

```bash
sudo ufw allow from 192.168.1.0/24 to any port 7777 proto tcp
```

Try it in the foreground first:

```bash
set -a; . ~/.config/whisperkey/server.env; set +a
whisper-local --serve --serve-host 0.0.0.0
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

## 2. The laptop

Set the key as a user environment variable (Windows PowerShell shown), then restart Whisper Local:

```powershell
[Environment]::SetEnvironmentVariable('WHISPER_LOCAL_API_KEY', '<key from the server>', 'User')
```

Turn remote transcription on in `user_settings.yaml`:

```yaml
whisper:
    remote:
        enabled: true
        url: http://192.168.1.20:7777
```

At startup the console shows `🌐 Remote transcription: http://192.168.1.20:7777 (home network
only, local fallback on)`. Each dictation then prints `✓ Transcribed (remote, 0.8s)`, or
`↩ Transcribing locally (...)` with the reason when it fell back.

## Settings

All under `whisper.remote`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Send recordings to the server |
| `url` | `""` | Server URL on the LAN, `http://` only |
| `api_key` | `""` | Used only when `WHISPER_LOCAL_API_KEY` is not set; one of the two is required |
| `require_private_network` | `true` | Refuse servers with a public address |
| `fallback_to_local` | `true` | Transcribe locally when the server fails; keeps the local model loaded |
| `connect_timeout` | `2` | Seconds to wait for the server to accept the connection |
| `timeout` | `30` | Seconds to wait for the transcription |
| `retry_after` | `60` | Seconds to skip the server after a failure |

## Limits

- Audio travels over the home LAN as plain HTTP. It never leaves the private network, but anyone
  who can watch your LAN traffic could capture it.
- Away from home, the first dictation after `retry_after` waits up to `connect_timeout` (2 s)
  before it falls back. Set `enabled: false` to skip that when you are away for a long time.
- The server's settings choose the model and hotwords; the laptop's model menu only changes its
  local fallback model.
- The laptop's language, initial prompt and smart prompt (selected text) are sent with each
  recording. The translate task is not; the server always transcribes.
- The server handles one recording at a time.

## Troubleshooting

| Message | Cause |
| --- | --- |
| `could not connect ... (timed out)` | Away from home, server off, service not running, or the firewall blocks the port |
| `... is not a home-network address` | The URL resolves to a public address; use the server's LAN IP |
| `did not prove it holds the API key` | A different machine at that address, or `WHISPER_LOCAL_API_KEY` differs between the two |
| `Remote transcription off: ... needs an API key` | `WHISPER_LOCAL_API_KEY` is not set on the laptop, or the app started before it was set |
