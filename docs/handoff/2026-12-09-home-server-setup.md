# Handoff: set up the home server for remote transcription

Written 2026-12-09 on the work laptop, for Tim (or Claude Code) on the home server. Read this
first, then `docs/remote-transcription.md`, which has the full setup guide.

## Goal

Run Whisper on the home server's GPU so that dictation on the work laptop is transcribed there
whenever the laptop is at home. Away from home the laptop transcribes locally; no VPN or
Tailscale is involved.

## Where things stand

- Branch `feature/remote-transcription`, pull request
  [#31](https://github.com/InsightfulAnalytics/whisper-local/pull/31). Not merged: it changes code,
  so it waits for a real test (this one) and Tim's review.
- CI and 14 unit tests pass (`tests/test_remote_transcription.py`), against a loopback server only.
  It has never run against a real server over the LAN.
- The laptop side is not configured yet. That happens after the server works (step 6).

### Decisions already made (do not reopen)

- **Home network only, no Tailscale.** The laptop already has a work VPN for use away from home,
  and remote transcription is only wanted at home. A first version used Tailscale; it was removed.
- **The server proves its identity before getting audio.** On another network the server's LAN IP
  may be someone else's machine, so the laptop asks the server to sign a random nonce with the
  shared key (`GET /v1/whisper-local/identity`) before it sends anything.
- **Shared key in `WHISPER_LOCAL_API_KEY`**, environment only, never in `user_settings.yaml`.
- **Local fallback stays on**, so dictation never stops working.
- **The server's own config chooses the model and hotwords** for every client.

## Steps

The commands assume a Linux server with systemd. On a Windows server, use the Windows notes
under each step.

### 1. Check the GPU

```bash
nvidia-smi          # note the GPU name, VRAM and driver version
```

With 8 GB or more of VRAM, use `large-v3-turbo` with `float16`. With less, use `medium` or
`small`. AMD GPUs need ROCm instead; see `docs/gpu-setup.md`.

### 2. Get the branch and install

```bash
git clone https://github.com/InsightfulAnalytics/whisper-local.git ~/whisper-local
cd ~/whisper-local
git switch feature/remote-transcription
uv venv ~/.local/share/whisper-local/venv --python 3.12
VIRTUAL_ENV=~/.local/share/whisper-local/venv uv pip install --editable ".[cuda]"
```

Do not use `packaging/linux/install.sh`: it sets up the desktop dictation app (Hyprland
shortcuts, tray), which a server does not need.

Possible snag: the package also installs desktop dependencies (sounddevice, pystray). `--serve`
should not import them, but if startup fails on a missing system library such as PortAudio,
install it (`sudo apt install libportaudio2`) rather than changing code, and note it in
`LEARNINGS.md`.

Windows: `py -3.12 -m venv`, then `pip install -e .` and the CUDA wheels from
`docs/gpu-setup.md` (NVIDIA, option A).

### 3. Configure the model

Run `whisper-local --serve` once and stop it with Ctrl+C. That creates
`~/.config/whisperkey/user_settings.yaml` (Windows: `%APPDATA%\whisperkey\user_settings.yaml`).
Set:

```yaml
whisper:
    model: large-v3-turbo
    device: cuda
    compute_type: float16
    hotwords: ["Power BI", "Microsoft Fabric", "DAX", "TMDL", "PBIP"]
```

Copy the real hotword list from the laptop's `%APPDATA%\whisperkey\user_settings.yaml` if Tim
has one; the server's list is the one that counts now.

### 4. Key, firewall and a foreground run

```bash
mkdir -p ~/.config/whisperkey
echo "WHISPER_LOCAL_API_KEY=$(openssl rand -hex 32)" > ~/.config/whisperkey/server.env
chmod 600 ~/.config/whisperkey/server.env
sudo ufw allow from 192.168.1.0/24 to any port 7777 proto tcp   # match the real LAN subnet
set -a; . ~/.config/whisperkey/server.env; set +a
whisper-local --serve --serve-host 0.0.0.0
```

The startup output should show `device = cuda` and `API key: required`. Do not forward port
7777 on the router.

Windows: set the key with
`[Environment]::SetEnvironmentVariable('WHISPER_LOCAL_API_KEY', '<key>', 'User')`, open a new
terminal, and allow the port with
`New-NetFirewallRule -DisplayName "Whisper Local" -Direction Inbound -Protocol TCP -LocalPort 7777 -RemoteAddress LocalSubnet -Action Allow`.

### 5. Verify from the server itself

In a second terminal (key loaded the same way):

```bash
curl -s http://127.0.0.1:7777/health
# Expect 401: no key
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:7777/v1/audio/transcriptions
# Expect text back: any short speech WAV
curl -s -H "Authorization: Bearer $WHISPER_LOCAL_API_KEY" \
  -F file=@sample.wav -F model=whisper-1 -F response_format=text \
  http://127.0.0.1:7777/v1/audio/transcriptions
```

Note how long the transcription takes. Then give the server a fixed LAN IP (a DHCP reservation
on the router) and install the service:

```bash
cp packaging/linux/whisper-local-server.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now whisper-local-server
sudo loginctl enable-linger "$USER"
journalctl --user -u whisper-local-server -n 30
```

Windows: a Task Scheduler task at logon running
`whisper-local --serve --serve-host 0.0.0.0`, or NSSM for a service.

### 6. The laptop (Tim, at work or at home)

1. Set `WHISPER_LOCAL_API_KEY` to the same key (user environment variable), then restart
   Whisper Local.
2. In `%APPDATA%\whisperkey\user_settings.yaml`:

   ```yaml
   whisper:
       remote:
           enabled: true
           url: http://<server LAN IP>:7777
   ```

3. Check the startup line `🌐 Remote transcription: ... (home network only, local fallback on)`,
   then dictate and look for `✓ Transcribed (remote, ...)`.
4. Turn the server off and dictate again: expect `↩ Transcribing locally`, with no crash and no
   delay of more than about 2 seconds.

## Optional: an LLM on the server

The server's GPU can also run Ollama for whisper-local's AI polish (`postprocess.llm`).
Do not point the laptop's `llm.endpoint` at the server yet: Ollama has no authentication and the
polish step has no identity check, so on another network the laptop would send dictated text to
whatever machine holds that IP. That needs its own change (for example routing polish through the
whisper-local server). Raise it as a follow-up instead of enabling it.

## Report back

- Server OS, GPU and VRAM, chosen model, transcription time for a 5-10 second clip.
- Anything that needed fixing. Commit fixes to `feature/remote-transcription` with a root cause
  in `LEARNINGS.md`, and push. Do not merge pull request #31; Tim reviews and merges it.
- Whether the step 6 checks passed, as a comment on pull request #31.
