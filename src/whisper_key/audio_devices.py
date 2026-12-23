# audio_devices.py
# Finds microphones in PortAudio's current device list by name. PortAudio
# renumbers devices whenever one is plugged in or removed, so a saved number can
# later point at something else (even a speaker loopback); a name cannot.
# Callers that share a process with AudioRecorder must hold PORTAUDIO_LOCK.

import re
from typing import Optional

import sounddevice as sd

# Windows adds a counter when a USB microphone moves to another port:
# "Microphone (C922 Webcam)" comes back as "Microphone (2- C922 Webcam)".
_PORT_COUNTER = re.compile(r'\((\d+)- ')


def _without_port_counter(name: str) -> str:
    return _PORT_COUNTER.sub('(', name)


# Substring match as a fallback: the config documents bare "WASAPI" as legal,
# while the host reports itself as "Windows WASAPI".
def _find_host_index(host_name: str) -> Optional[int]:
    wanted = host_name.lower().strip()
    names = [host['name'].lower() for host in sd.query_hostapis()]
    if wanted in names:
        return names.index(wanted)
    return next((index for index, name in enumerate(names) if wanted in name), None)


# Looks for a connected microphone by name, on one host API when given (the same
# microphone is listed once per host API). An exact match wins, so two identical
# microphones that differ only in the port counter stay distinguishable.
def find_microphone(name: str, host_name: Optional[str] = None) -> Optional[int]:
    host_index = _find_host_index(host_name) if host_name else None
    if host_name and host_index is None:
        return None
    candidates = [(index, info['name']) for index, info in enumerate(sd.query_devices())
                  if info.get('max_input_channels', 0) > 0
                  and (host_index is None or info['hostapi'] == host_index)]
    for index, candidate in candidates:
        if candidate == name:
            return index
    for index, candidate in candidates:
        if _without_port_counter(candidate) == _without_port_counter(name):
            return index
    return None


# The host API's default input, or its first input if it names no default.
def find_host_default_microphone(host_name: str) -> Optional[int]:
    host_index = _find_host_index(host_name)
    if host_index is None:
        return None
    default_input = sd.query_hostapis(host_index).get('default_input_device', -1)
    if default_input is not None and default_input >= 0:
        if sd.query_devices(default_input).get('max_input_channels', 0) > 0:
            return default_input
    for index, info in enumerate(sd.query_devices()):
        if info['hostapi'] == host_index and info.get('max_input_channels', 0) > 0:
            return index
    return None


# The microphone to open for a configured name ("default" or None means no
# preference). While the named one is unplugged, the host API's default stands
# in; None means PortAudio's own default.
def resolve_microphone(name: Optional[str], host_name: Optional[str]) -> Optional[int]:
    if name and name != "default":
        index = find_microphone(name, host_name)
        if index is not None:
            return index
    return find_host_default_microphone(host_name) if host_name else None
