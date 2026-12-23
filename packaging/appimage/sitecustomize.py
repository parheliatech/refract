"""Start system programs with the environment the user had.

AppRun points GTK, GStreamer, Python and PipeWire at the copies inside the
AppImage. zenity or kscreen-doctor started with those settings would load
our files into the system's libraries, so child processes get the original
values back.
"""

import os
import subprocess


def user_env(environ):
    env = dict(environ)
    for name in env.pop("REFRACT_OWN_VARS", "").split():
        env.pop(name, None)
        original = env.pop("REFRACT_ORIG_" + name, None)
        if original is not None:
            env[name] = original
    return env


class _Popen(subprocess.Popen):
    def __init__(self, args, *rest, **kw):
        # env is the 11th positional parameter; nothing here passes it so
        if kw.get("env") is None:
            kw["env"] = user_env(os.environ)
        super().__init__(args, *rest, **kw)


subprocess.Popen = _Popen
