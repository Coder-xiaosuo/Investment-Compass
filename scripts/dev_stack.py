"""Run the local application stack. Ctrl-C stops only the processes started here."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
LOCAL.mkdir(exist_ok=True, mode=0o700)
PYTHON = ROOT / "python-service/.venv/bin/python"


def main():
    java = (
        Path(os.environ["JAVA_HOME"]) / "bin/java" if os.environ.get("JAVA_HOME") else shutil.which("java")
    )
    if not java:
        raise RuntimeError("需要 JDK 21")
    (jar,) = (ROOT / "java-backend/target").glob("Investment-Compass-*.jar")
    services = [
        ("java", "java-backend", [java, "-jar", jar]),
        (
            "python",
            "python-service",
            [PYTHON, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8002"],
        ),
        (
            "vite",
            "frontend",
            [ROOT / "frontend/node_modules/.bin/vite", "--host", "127.0.0.1", "--strictPort"],
        ),
    ]
    children = {}
    try:
        for name, cwd, command in services:
            with (LOCAL / (name + ".log")).open("w") as log:
                children[name] = subprocess.Popen(command, cwd=ROOT / cwd, stdout=log, stderr=log)
        print("http://127.0.0.1:5173  http://127.0.0.1:8002/ready", flush=True)
        while True:
            for name, child in children.items():
                if child.poll() is not None:
                    raise RuntimeError(f"{name} 已退出，检查 .local/{name}.log")
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for child in children.values():
            if child.poll() is None:
                child.terminate()
        for child in children.values():
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    sys.exit(main())
