import importlib
import time
import traceback
from pathlib import Path


def run(page):
    import worker

    while True:
        try:
            importlib.reload(worker).collect(page)
            return
        except Exception:
            with open("issues.log", "a", encoding="utf8") as f:
                traceback.print_exc(file=f)
            print("paused", flush=True)
            for i in range(3600):
                if Path("retry.flag").exists():
                    Path("retry.flag").unlink()
                    break
                time.sleep(1)
            else:
                return
