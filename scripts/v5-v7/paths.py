"""Avoid ALSA_CONFIG_PATH tokenization on whitespace and list separators.

When the install path contains a separator, give the test child read-only
descriptors for its generated ALSA configuration and plugin directory.
Do not touch the files, system ALSA settings, real-device path or verifier.
"""
import contextlib
import os
from pathlib import Path
import runpy
import subprocess
import sys

original = subprocess.Popen


def test_process(*args, **kwargs):
    env = kwargs.get("env") or {}
    if not all(k in env for k in ("ALSA_CONFIG_PATH", "ALSA_PLUGIN_DIR", "V5_PLAN", "V5_EVENTS", "V5_TIMES")):
        return original(*args, **kwargs)
    env = env.copy()
    with contextlib.ExitStack() as closing:
        extra = []
        for key, flags in (("ALSA_CONFIG_PATH", 0), ("ALSA_PLUGIN_DIR", os.O_DIRECTORY)):
            fd = os.open(env[key], os.O_RDONLY | flags)
            closing.callback(os.close, fd)
            env[key] = f"/proc/self/fd/{fd}"
            extra.append(fd)
        kwargs["env"] = env
        kwargs["pass_fds"] = tuple(kwargs.get("pass_fds", ())) + tuple(extra)
        return original(*args, **kwargs)


if __name__ == "__main__":
    sys.argv = sys.argv[1:]
    program = Path(sys.argv[0]).resolve()
    sys.path.insert(0, str(program.parent))
    subprocess.Popen = test_process
    try:
        runpy.run_path(str(program), run_name="__main__")
    finally:
        subprocess.Popen = original
