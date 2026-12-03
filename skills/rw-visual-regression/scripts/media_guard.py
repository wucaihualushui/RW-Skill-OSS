"""Media executables and input options for local, self-contained files."""
import os
from pathlib import Path


MEDIA_INPUT_OPTIONS = (
    "-protocol_whitelist", "file",
    "-format_whitelist",
    "mov,matroska,avi,mpegts,mpeg,flv,asf,mxf,nut,ogg,wav,mp3,flac,aac,aiff,caf,"
    "w64,wv,ape,amr,tta,ac3,eac3,dts,au,gif,apng",
)


def find_media_tool(name):
    # Resolve from explicit absolute PATH directories, without Windows' implicit cwd lookup
    # or the command-shell dispatch used for .bat and .cmd wrappers.
    filename = name + ".exe" if os.name == "nt" else name
    for entry in os.get_exec_path():
        directory = Path(entry)
        if directory.is_absolute():
            executable = directory / filename
            if executable.is_file() and os.access(executable, os.X_OK):
                return str(executable)
    return None
